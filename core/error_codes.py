"""Every error code the API can return.

The backend sends codes, not sentences. Turkish lives in the frontend
translation file, which means one place to change wording, one place to add a
language, and no user-facing text compiled into the API.

Adding a code is a backwards-compatible change. Removing or renaming one is a
breaking change and needs a new API version — a client switching on a code it
no longer receives falls through to nothing.
"""

from __future__ import annotations

from django.db import models


class ErrorCode(models.TextChoices):
    # Generic ---------------------------------------------------------------
    VALIDATION_ERROR = "VALIDATION_ERROR", "Request failed validation"
    NOT_FOUND = "NOT_FOUND", "Record not found"
    PERMISSION_DENIED = "PERMISSION_DENIED", "Insufficient permissions"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED", "Authentication failed"
    INTERNAL_ERROR = "INTERNAL_ERROR", "Unexpected server error"
    THROTTLED = "THROTTLED", "Rate limit exceeded"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE", "A required service is not available"
    CONSTRAINT_VIOLATION = "CONSTRAINT_VIOLATION", "The request violates a database constraint"
    API_VERSION_SUNSET = "API_VERSION_SUNSET", "This API version is no longer served"

    # Field level -----------------------------------------------------------
    INVALID_TAX_NUMBER = "INVALID_TAX_NUMBER", "Tax number failed its check digit"
    INVALID_NATIONAL_ID = "INVALID_NATIONAL_ID", "National ID failed its check digit"
    INVALID_PHONE = "INVALID_PHONE", "Phone number is not a valid Turkish number"
    INVALID_POSTAL_CODE = "INVALID_POSTAL_CODE", "Postal code must be five digits"
    END_DATE_BEFORE_START_DATE = (
        "END_DATE_BEFORE_START_DATE",
        "End date must be after the start date",
    )
    FINISHED_BEFORE_STARTED = (
        "FINISHED_BEFORE_STARTED",
        "A visit cannot finish before it started; one that crosses midnight is not supported",
    )
    INSTALLATION_DATE_IN_FUTURE = (
        "INSTALLATION_DATE_IN_FUTURE",
        "Installation date cannot be in the future",
    )
    PLANNED_DATE_OUTSIDE_PERIOD = (
        "PLANNED_DATE_OUTSIDE_PERIOD",
        "A planned visit's day must fall inside its month",
    )
    PLANNED_DATE_IN_PAST = "PLANNED_DATE_IN_PAST", "A visit cannot be planned for a past day"
    CHECKLIST_NOTE_REQUIRED = (
        "CHECKLIST_NOTE_REQUIRED",
        "An item marked attention needed says why, where the form asks for a note",
    )
    CHECKLIST_INCOMPLETE = (
        "CHECKLIST_INCOMPLETE",
        "A completed visit answers every item its period listed when the form was loaded",
    )
    CHECKLIST_ITEM_NOT_IN_PERIOD = (
        "CHECKLIST_ITEM_NOT_IN_PERIOD",
        "The answered item is not on the form of the visit's period",
    )
    CHECKLIST_PERIOD_MONTHS_TAKEN = (
        "CHECKLIST_PERIOD_MONTHS_TAKEN",
        "The form already has a live period of that many months",
    )
    CHECKLIST_LAST_PERIOD = (
        "CHECKLIST_LAST_PERIOD",
        "The form needs at least one live period, so the last one cannot be archived",
    )
    CHECKLIST_REORDER_MISMATCH = (
        "CHECKLIST_REORDER_MISMATCH",
        "The list must name each live item of the period exactly once",
    )

    # Conflict --------------------------------------------------------------
    RECORD_IN_USE = "RECORD_IN_USE", "Record is referenced by other records"
    DUPLICATE_REGISTRATION_NUMBER = (
        "DUPLICATE_REGISTRATION_NUMBER",
        "Registration number already exists for this company",
    )
    DUPLICATE_CONTRACT_NUMBER = (
        "DUPLICATE_CONTRACT_NUMBER",
        "Contract number already exists for this company",
    )
    DUPLICATE_TAX_NUMBER = (
        "DUPLICATE_TAX_NUMBER",
        "Tax number already belongs to another customer of this company",
    )
    DUPLICATE_NATIONAL_ID = (
        "DUPLICATE_NATIONAL_ID",
        "National ID already belongs to another customer of this company",
    )
    EMAIL_ALREADY_REGISTERED = "EMAIL_ALREADY_REGISTERED", "E-mail address is already registered"
    INVITATION_ALREADY_PENDING = (
        "INVITATION_ALREADY_PENDING",
        "This address already holds an invitation that has not been accepted",
    )
    IDEMPOTENCY_KEY_REUSED = (
        "IDEMPOTENCY_KEY_REUSED",
        "Idempotency key was reused with a different request body",
    )
    IDEMPOTENCY_KEY_REQUIRED = (
        "IDEMPOTENCY_KEY_REQUIRED",
        "This request must carry an Idempotency-Key header",
    )
    IDEMPOTENCY_KEY_IN_FLIGHT = (
        "IDEMPOTENCY_KEY_IN_FLIGHT",
        "A request with this Idempotency-Key is still being processed; retry later",
    )

    # Business rules --------------------------------------------------------
    ELEVATOR_ALREADY_CONTRACTED = (
        "ELEVATOR_ALREADY_CONTRACTED",
        "Elevator is already covered by an open contract",
    )
    CONTRACT_NOT_DRAFT = ("CONTRACT_NOT_DRAFT", "Only a draft contract can be activated")
    CONTRACT_HAS_NO_ELEVATORS = (
        "CONTRACT_HAS_NO_ELEVATORS",
        "A contract that covers no elevator cannot be activated",
    )
    CONTRACT_VAT_MISSING = (
        "CONTRACT_VAT_MISSING",
        "A contract with no VAT rate cannot be activated",
    )
    CONTRACT_ALREADY_ENDED = (
        "CONTRACT_ALREADY_ENDED",
        "A contract whose end date has passed cannot be activated",
    )
    CONTRACT_NOT_RENEWABLE = (
        "CONTRACT_NOT_RENEWABLE",
        "Only an active or expired contract can be renewed",
    )
    CONTRACT_CLOSED = (
        "CONTRACT_CLOSED",
        "Elevators can only be changed on a draft or active contract",
    )
    ELEVATOR_OF_ANOTHER_CUSTOMER = (
        "ELEVATOR_OF_ANOTHER_CUSTOMER",
        "The elevator belongs to another customer than the contract's",
    )
    VISIT_DATE_IN_FUTURE = (
        "VISIT_DATE_IN_FUTURE",
        "A visit cannot be dated after today",
    )
    NO_ACTIVE_CONTRACT_FOR_ELEVATOR = (
        "NO_ACTIVE_CONTRACT_FOR_ELEVATOR",
        "The named contract is not active or does not cover this elevator",
    )
    CONTACT_NOT_OF_CUSTOMER = (
        "CONTACT_NOT_OF_CUSTOMER",
        "The contact does not belong to this customer",
    )
    CONTACT_HAS_NO_EMAIL = (
        "CONTACT_HAS_NO_EMAIL",
        "The contact has no e-mail address to send a portal invitation to",
    )
    PORTAL_ACCOUNT_ALREADY_ACTIVE = (
        "PORTAL_ACCOUNT_ALREADY_ACTIVE",
        "This contact already has an active portal account",
    )
    PORTAL_EMAIL_IN_USE = (
        "PORTAL_EMAIL_IN_USE",
        "Another active portal account already uses this e-mail address",
    )
    INVOICE_TRANSITION_NOT_ALLOWED = (
        "INVOICE_TRANSITION_NOT_ALLOWED",
        "The invoice draft is not in a state this action can be taken from",
    )
    SIGNATURE_EXISTS = "SIGNATURE_EXISTS", "This visit already has its signature"
    SIGNATURE_NOT_EXPECTED = (
        "SIGNATURE_NOT_EXPECTED",
        "The visit was not recorded as signed, so it takes no signature",
    )
    SIGNATURE_CANNOT_BE_DELETED = (
        "SIGNATURE_CANNOT_BE_DELETED",
        "A visit's signature is kept for good and cannot be deleted",
    )
    INVOICE_LINES_NEED_PRICE = (
        "INVOICE_LINES_NEED_PRICE",
        "Every line needs a price before the draft can be issued",
    )
    MONTHLY_REPORT_NEEDS_EMAIL = (
        "MONTHLY_REPORT_NEEDS_EMAIL",
        "A contact without an e-mail address cannot receive the monthly report",
    )
    ADDRESS_EMPTY = (
        "ADDRESS_EMPTY",
        "An address needs a neighbourhood, a street, a number or a note",
    )
    REPORT_NO_RECIPIENT = (
        "REPORT_NO_RECIPIENT",
        "Nobody on this customer is set to receive the monthly report",
    )
    REPORT_FILE_CANNOT_BE_DELETED = (
        "REPORT_FILE_CANNOT_BE_DELETED",
        "A monthly report's file belongs to the report and cannot be deleted",
    )
    CATEGORY_NOT_UPLOADABLE = (
        "CATEGORY_NOT_UPLOADABLE",
        "Files of this category are made by the server and cannot be uploaded",
    )
    DUPLICATE_INVOICE_NUMBER = (
        "DUPLICATE_INVOICE_NUMBER",
        "Another issued invoice of this company already has this number",
    )
    PRICE_INCREASE_WITHOUT_TERMS = (
        "PRICE_INCREASE_WITHOUT_TERMS",
        "A price increase needs the terms copied: without them there are no prices",
    )
    FAULT_VISIT_OTHER_ELEVATOR = (
        "FAULT_VISIT_OTHER_ELEVATOR",
        "The visit named as the fault's source is of another elevator",
    )
    QUOTE_TRANSITION_NOT_ALLOWED = (
        "QUOTE_TRANSITION_NOT_ALLOWED",
        "The quote is not in a state this action can be taken from",
    )
    QUOTE_EXPIRED = (
        "QUOTE_EXPIRED",
        "The quote's validity has passed; prepare a new one",
    )
    QUOTE_EMPTY = (
        "QUOTE_EMPTY",
        "A quote needs an amount before it is sent",
    )
    QUOTE_NONCONFORMITY_OTHER_ELEVATOR = (
        "QUOTE_NONCONFORMITY_OTHER_ELEVATOR",
        "The nonconformity was found on another lift",
    )
    FAULT_TRANSITION_NOT_ALLOWED = (
        "FAULT_TRANSITION_NOT_ALLOWED",
        "The fault is not in a state this action can be taken from",
    )
    PLAN_ROW_CLOSED = (
        "PLAN_ROW_CLOSED",
        "The planned visit is done or cancelled; its day can no longer change",
    )
    NOTIFICATION_EMAIL_LOCKED = (
        "NOTIFICATION_EMAIL_LOCKED",
        "This notification is always e-mailed and cannot be turned off",
    )
    LAST_OWNER_CANNOT_BE_DEACTIVATED = (
        "LAST_OWNER_CANNOT_BE_DEACTIVATED",
        "A company must keep at least one active owner",
    )
    ONLY_FIELD_STAFF_ARE_ASSIGNED = (
        "ONLY_FIELD_STAFF_ARE_ASSIGNED",
        "Customer assignments apply to field staff only",
    )
    # Deprecated: no longer returned, replaced by ONLY_FIELD_STAFF_ARE_ASSIGNED
    # once assignments followed the role's `field_staff` flag. Kept in the enum
    # for one release so a client switching on it still type-checks.
    ONLY_TECHNICIANS_ARE_ASSIGNED = (
        "ONLY_TECHNICIANS_ARE_ASSIGNED",
        "Deprecated: replaced by ONLY_FIELD_STAFF_ARE_ASSIGNED",
    )
    TECHNICIAN_RECORDS_OWN_VISITS = (
        "TECHNICIAN_RECORDS_OWN_VISITS",
        "A technician records maintenance visits in their own name only",
    )
    CANNOT_DEACTIVATE_SELF = (
        "CANNOT_DEACTIVATE_SELF",
        "A user cannot deactivate their own account",
    )
    BUILDING_CUSTOMER_MISMATCH = (
        "BUILDING_CUSTOMER_MISMATCH",
        "A building in a complex must share the complex's customer",
    )
    TERMINATION_REASON_REQUIRED = (
        "TERMINATION_REASON_REQUIRED",
        "A termination reason is required",
    )
    FIELD_REQUIRED_FOR_CUSTOMER_TYPE = (
        "FIELD_REQUIRED_FOR_CUSTOMER_TYPE",
        "This customer type requires this field",
    )
    FIELD_NOT_VALID_FOR_CUSTOMER_TYPE = (
        "FIELD_NOT_VALID_FOR_CUSTOMER_TYPE",
        "This field does not apply to this customer type",
    )
    STATUS_NOT_USER_SELECTABLE = (
        "STATUS_NOT_USER_SELECTABLE",
        "This status is assigned by the system",
    )
    # The ledger (F0).
    CURRENCY_MISMATCH = (
        "CURRENCY_MISMATCH",
        "The amount's currency differs from its account's or its cash account's",
    )
    PERIOD_CLOSED = (
        "PERIOD_CLOSED",
        "The date falls in a period the firm has closed",
    )
    STOCK_INSUFFICIENT = (
        "STOCK_INSUFFICIENT",
        "The store does not hold that many of this part",
    )
    SMS_NOT_SET_UP = (
        "SMS_NOT_SET_UP",
        "No SMS provider is set up for this firm",
    )
    SMS_OPT_OUT_MISSING = (
        "SMS_OPT_OUT_MISSING",
        "A commercial SMS needs the firm's opt-out line in its settings",
    )
    NOTE_MOVE_NOT_ALLOWED = (
        "NOTE_MOVE_NOT_ALLOWED",
        "The cheque or note cannot move to that status from where it is",
    )
    EINVOICE_NOT_SET_UP = (
        "EINVOICE_NOT_SET_UP",
        "No e-invoice integrator is connected for this firm",
    )
    EINVOICE_REFUSED = (
        "EINVOICE_REFUSED",
        "The e-invoice integrator refused the request or could not be reached",
    )
    EINVOICE_NOT_CANCELLABLE = (
        "EINVOICE_NOT_CANCELLABLE",
        "This e-invoice can no longer be cancelled from here",
    )
    CHECK_IN_EXISTS = (
        "CHECK_IN_EXISTS",
        "This visit or fault already has a location check-in",
    )
    ASSISTANT_NOT_SET_UP = (
        "ASSISTANT_NOT_SET_UP",
        "The assistant is not connected on this server",
    )
    ASSISTANT_OFF = "ASSISTANT_OFF", "The assistant is turned off for this firm"
    ASSISTANT_LIMIT_REACHED = (
        "ASSISTANT_LIMIT_REACHED",
        "The firm has used this month's assistant questions",
    )
    PROJECT_CLOSED = (
        "PROJECT_CLOSED",
        "This project is handed over or cancelled and can no longer change",
    )
    PROJECT_STAGE_NOT_ALLOWED = (
        "PROJECT_STAGE_NOT_ALLOWED",
        "A project only moves forward, one stage at a time, and is handed over last",
    )
    PART_USE_CLOSED = (
        "PART_USE_CLOSED",
        "Parts can no longer be added to or taken off this job",
    )
    ALREADY_REVERSED = (
        "ALREADY_REVERSED",
        "This document has already been cancelled",
    )
    LINK_ALREADY_REVOKED = (
        "LINK_ALREADY_REVOKED",
        "This document link has already been revoked",
    )
    INVOICE_HAS_COLLECTIONS = (
        "INVOICE_HAS_COLLECTIONS",
        "Collections are applied to this invoice; cancel them first",
    )
    OVERPAYMENT_ON_INVOICE = (
        "OVERPAYMENT_ON_INVOICE",
        "The amount applied exceeds the invoice's remaining balance",
    )

    # Authentication --------------------------------------------------------
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS", "E-mail or password is incorrect"
    # Kept under its original name: renaming a code is a breaking change, and
    # this is the one the sign-in screen already switches on. What it means has
    # narrowed — 7.4 counts failures per e-mail *and* address, so what is locked
    # is this caller for fifteen minutes, not the account. The same person
    # signing in from anywhere else is unaffected, and the wording says address
    # rather than account so a translation of it cannot promise otherwise.
    ACCOUNT_LOCKED = (
        "ACCOUNT_LOCKED",
        "Too many failed attempts from this address; try again later",
    )
    ACCOUNT_INACTIVE = "ACCOUNT_INACTIVE", "Account is not active"
    TOKEN_INVALID = "TOKEN_INVALID", "Token is invalid or has already been used"
    TOKEN_EXPIRED = "TOKEN_EXPIRED", "Token has expired"
    EMAIL_NOT_VERIFIED = "EMAIL_NOT_VERIFIED", "E-mail address has not been verified"

    # Attachments -----------------------------------------------------------
    FILE_TOO_LARGE = "FILE_TOO_LARGE", "File exceeds the 10 MB limit"
    UNSUPPORTED_MIME_TYPE = "UNSUPPORTED_MIME_TYPE", "File type is not accepted"
    UPLOAD_NOT_COMPLETED = (
        "UPLOAD_NOT_COMPLETED",
        "No uploaded object was found for this key",
    )
    ATTACHMENT_TARGET_MISMATCH = (
        "ATTACHMENT_TARGET_MISMATCH",
        "Attachment does not belong to the record it is being linked to",
    )
