"""The published contract.

`openapi/v1.yaml` is not a by-product — it is what the frontend's client is
generated from and what a second consumer would integrate against. These tests
guard the parts of it that no other test would notice going wrong, because a
contract can be perfectly valid and still be wrong.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from core.error_codes import ErrorCode
from tests.test_pagination_ordering import _routed_views

SPEC_PATH = Path(__file__).resolve().parent.parent / "openapi" / "v1.yaml"


@pytest.fixture(scope="module")
def spec() -> dict:
    if not SPEC_PATH.exists():  # pragma: no cover - only before the first build
        pytest.fail("openapi/v1.yaml is missing. Run `make spec`.")
    return yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))


class TestErrorVocabulary:
    def test_every_code_the_api_can_return_is_in_the_contract(self, spec):
        published = set(spec["components"]["schemas"]["ErrorCode"]["enum"])
        declared = {code.value for code in ErrorCode}

        # A code the client has never heard of arrives as a blank message on a
        # screen, for an error nobody can then reproduce from the report.
        assert declared - published == set()

    def test_the_contract_invents_no_codes_of_its_own(self, spec):
        published = set(spec["components"]["schemas"]["ErrorCode"]["enum"])
        declared = {code.value for code in ErrorCode}

        # The other direction matters too: a code left in the contract after
        # being removed from the enum is a branch the client keeps handling for
        # a case that can no longer happen.
        assert published - declared == set()

    def test_the_error_envelope_carries_a_request_id(self, spec):
        envelope = spec["components"]["schemas"]["ErrorResponse"]
        error = envelope["properties"]["error"]

        assert set(error["required"]) == {"code", "request_id"}
        # No `message`: the words live in the client's translation file, so
        # wording changes in one place and a second language does not touch the
        # API.
        assert "message" not in error["properties"]


class TestTheContractItself:
    def test_it_is_generated_in_english(self, spec):
        text = SPEC_PATH.read_text(encoding="utf-8")
        turkish = set("çğıöşüÇĞİÖŞÜ")

        # The application runs in Turkish, which means Django activates that
        # language for management commands too. Left alone, DRF's own translated
        # help strings for paging end up documenting the frontend's generated
        # client.
        offenders = [line for line in text.splitlines() if turkish & set(line)]
        assert offenders == []

    def test_every_path_is_versioned_or_infrastructure(self, spec):
        for path in spec["paths"]:
            # /health and /ready are deliberately outside the version prefix —
            # a load balancer does not negotiate versions — and they are not in
            # the schema at all, so anything here must be versioned.
            assert path.startswith("/api/v1/"), path

    def test_no_endpoint_is_published_without_a_security_scheme(self, spec):
        public = {
            "/api/v1/auth/register",
            "/api/v1/auth/login",
            "/api/v1/auth/refresh",
            "/api/v1/auth/password-reset",
            "/api/v1/auth/password-reset/confirm",
            "/api/v1/auth/email/verify",
            "/api/v1/invitations/accept",
        }
        for path, operations in spec["paths"].items():
            for method, operation in operations.items():
                if method not in {"get", "post", "patch", "put", "delete"}:
                    continue
                if path in public or path.startswith("/api/v1/invitations/verify/"):
                    continue
                # The public fault report from the QR sticker (M4): anonymous by
                # design, and the only write that is.
                if path == "/api/v1/public/elevators/{qr_token}/faults/":
                    continue
                # F3: a shared document, opened by its token alone.
                if path.startswith("/api/v1/public/documents/{token}/"):
                    continue
                # An endpoint published without a scheme reads to a generated
                # client as one that needs no token, and the mistake is only
                # found by the person who gets a 401 they did not expect.
                assert operation.get("security"), f"{method.upper()} {path}"


class TestWhatProductionServesOfIt:
    """Neither `/schema/` nor `/docs/` is routed outside DEBUG.

    The suite runs with `DEBUG = False`, so this is the production URLconf and
    not a simulation of one — `urlpatterns` is built at import time and no
    `override_settings` would move it.

    `/docs/` is 8.13. `/schema/` is a deviation from the 8.6 inventory, recorded
    with its reasoning; the short version is that the frontend now pulls the
    contract from the published `openapi/v1.yaml` rather than from a running
    backend, which leaves the endpoint with no reader, a second copy of a
    document free to disagree with the committed one, and a full schema build on
    every unauthenticated request. Asserted here because the alternative is a
    reader of `config/urls.py` noticing an `if`.
    """

    @pytest.mark.parametrize("path", ["/schema/", "/docs/"])
    def test_it_is_not_routed(self, client, db, path):
        assert client.get(path).status_code == 404

    def test_the_committed_contract_is_the_one_that_is_published(self, spec):
        # The consequence of the above: this file is the only copy anyone can
        # read, so the tests over it are the only gate the contract has.
        assert SPEC_PATH.exists()
        assert spec["openapi"].startswith("3.")


class TestTheSchemaMatchesTheServer:
    """The gap the other tests in this file did not cover.

    Everything above checks that the document is internally consistent. That is
    not the same as checking it describes this server: the pagination envelope
    was declared as DRF's default for months while the server sent something
    else entirely, and every test passed because none of them ever compared a
    real response to the schema.
    """

    def test_a_list_response_has_exactly_the_keys_the_schema_declares(self, spec, db):
        from django.urls import reverse
        from rest_framework.test import APIClient

        from apps.users.services import issue_tokens, register_company

        _, owner = register_company(
            legal_name="Firm Ltd",
            display_name="Firm",
            first_name="F",
            last_name="Owner",
            email="owner@example.com",
            password="correct-horse-battery",
        )
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(owner).access}")

        body = client.get(reverse("customer-list")).data
        declared = spec["components"]["schemas"]["PaginatedCustomerReadList"]

        assert set(body.keys()) == set(declared["properties"].keys())
        assert set(body["pagination"].keys()) == set(
            declared["properties"]["pagination"]["properties"].keys()
        )

    def test_every_list_endpoint_shares_that_envelope(self, spec):
        paginated = [
            name
            for name in spec["components"]["schemas"]
            if name.startswith("Paginated") and name.endswith("List")
        ]
        assert paginated, "no paginated schemas found — the naming convention changed"

        # The one list that carries more than a page: the ledger's accounts add
        # `totals` beside the envelope (F0 spec, "the list carries totals"),
        # summed over every row the filters select rather than over the page.
        # The envelope itself is unchanged; any other addition is a decision to
        # be argued for here, not inherited.
        beside_the_envelope = {"PaginatedAccountReadList": {"totals"}}
        for name in paginated:
            # One shape everywhere. A client that learns the envelope once should
            # not meet a second one on the ninth endpoint.
            assert set(spec["components"]["schemas"][name]["properties"]) == {
                "results",
                "pagination",
            } | beside_the_envelope.get(name, set()), name


class TestNullableAddressNames:
    """A name behind a nullable foreign key has to be declared nullable.

    A customer address, a building and a complex all allow no neighbourhood.
    A contract that says `string` there produces a client which reads the field
    as always present — the types compile and the screen renders nothing.
    """

    @pytest.mark.parametrize("schema", ["CustomerAddressRead", "BuildingRead", "ComplexRead"])
    @pytest.mark.parametrize("field", ["neighborhood_name", "district_name", "province_name"])
    def test_the_name_fields_are_declared_nullable(self, spec, schema, field):
        properties = spec["components"]["schemas"][schema]["properties"]
        assert properties[field].get("nullable") is True

    @pytest.mark.parametrize("schema", ["CustomerAddressRead", "BuildingRead", "ComplexRead"])
    @pytest.mark.parametrize("field", ["district_id", "province_id"])
    def test_the_id_fields_are_declared_nullable(self, spec, schema, field):
        properties = spec["components"]["schemas"][schema]["properties"]
        assert properties[field].get("nullable") is True


class TestTheContractDescribesWhatWritesReturn:
    """A create or an edit answers with the record as it is read, id included.

    TenantViewSet always did; the contract said otherwise for every endpoint
    built on it, so the web client typed fourteen responses as the request body
    they echoed — no `id`, none of the read-only fields — and cast around it.
    """

    def test_no_success_response_is_a_write_shape(self, spec):
        offenders = []
        for path, operations in spec["paths"].items():
            for method, operation in operations.items():
                if method not in ("post", "put", "patch"):
                    continue
                for code, response in operation.get("responses", {}).items():
                    if not code.startswith("2"):
                        continue
                    schema = (
                        response.get("content", {}).get("application/json", {}).get("schema", {})
                    )
                    ref = schema.get("$ref", "")
                    if ref.endswith("Write"):
                        offenders.append(
                            f"{method.upper()} {path} {code} -> {ref.rsplit('/', 1)[-1]}"
                        )
        assert offenders == []


class TestEditBodiesAreWhatTheEditValidates:
    def test_a_fault_edit_is_described_with_the_edit_serializer(self, spec):
        operation = spec["paths"]["/api/v1/faults/{id}/"]["patch"]
        body = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        assert body.endswith("/PatchedFaultEditRequest")


class TestAnEditSchemaReachesPatch:
    """PATCH routes to `partial_update`. A viewset that declares its edit body on
    `update` alone leaves PATCH described by the default serializer — three
    endpoints shipped like that (faults #111, inspections, non-conformities)."""

    def test_no_viewset_annotates_update_without_partial_update(self):
        offenders = []
        for view in _routed_views():
            # extend_schema keeps a method's override in `kwargs["schema"]`.
            update = view.__dict__.get("update")
            if update is None or "schema" not in (getattr(update, "kwargs", None) or {}):
                continue
            partial = view.__dict__.get("partial_update")
            if partial is None or "schema" not in (getattr(partial, "kwargs", None) or {}):
                offenders.append(f"{view.__module__}.{view.__qualname__}")
        # Views whose write serializer already is the edit serializer are fine
        # either way; listing them here would be noise, so they declare both.
        assert offenders == []
