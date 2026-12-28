"""What the endpoints accept. These check the shape of a request; what it means is checked by the service it goes to.

A name that isn't known is refused rather than ignored: somebody who misspells `maxAgeMinutes` should hear about it,
not find out when nothing goes stale."""
from rest_framework import serializers

from core.http import body, fail

from .categories import CATEGORIES, Invalid, parse_moment
from .models import Connection

KEY = r"^[a-z][a-z0-9-]{1,39}\Z"


class Strict(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, dict) and (unknown := [str(name) for name in data if name not in self.fields]):
            raise serializers.ValidationError({unknown[0][:60]: "isn’t something this accepts."})
        return super().to_internal_value(data)


class YesNo(serializers.BooleanField):
    def to_internal_value(self, data):
        if not isinstance(data, bool):
            raise serializers.ValidationError("is true or false.")
        return data


class Words(serializers.CharField):
    """Text, and only text: a number or a list isn't turned into some."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            raise serializers.ValidationError("is text.")
        return super().to_internal_value(data)


class Moment(serializers.Field):
    def to_internal_value(self, data):
        try:
            return parse_moment(data if isinstance(data, str) else None)
        except Invalid:
            raise serializers.ValidationError("is a date, such as 2027-01-31 or 2027-01-31T08:00:00Z.") from None

    def to_representation(self, value):
        return value


class Category(serializers.ChoiceField):
    def __init__(self, **options):
        super().__init__(choices=list(CATEGORIES), **options)


def reason(**options):
    return Words(min_length=3, max_length=1000, **options)


def optional(longest):
    return Words(max_length=longest, required=False, allow_null=True, allow_blank=True)


class Anything(serializers.DictField):
    """An object whose inside its service checks."""

    def __init__(self, **options):
        super().__init__(child=serializers.JSONField(allow_null=True), **options)


class ConnectionChange(Strict):
    name = Words(max_length=80, required=False)
    systemType = serializers.ChoiceField(choices=Connection.SYSTEMS, required=False)
    environment = serializers.ChoiceField(choices=Connection.ENVIRONMENTS, required=False)
    baseUrl = Words(max_length=300, required=False)
    apiVersion = optional(40)
    testPath = optional(300)
    authType = serializers.ChoiceField(choices=Connection.AUTH, required=False)
    authSettings = Anything(required=False)
    headers = Anything(required=False)
    caCertificate = Words(max_length=50000, required=False, allow_null=True, allow_blank=True, trim_whitespace=False)
    limits = Anything(required=False)
    capabilities = serializers.ListField(child=Words(max_length=60), max_length=len(CATEGORIES), required=False)

    def validate(self, values):
        return {name: value or None if name in ("apiVersion", "testPath", "caCertificate") else value for name, value in values.items()}


class NewConnection(ConnectionChange):
    key = serializers.RegexField(KEY, error_messages={"invalid": "is 2 to 40 lower-case letters, numbers and dashes, starting with a letter."})
    adapter = Words(max_length=60)
    name = Words(max_length=80)
    systemType = serializers.ChoiceField(choices=Connection.SYSTEMS)
    environment = serializers.ChoiceField(choices=Connection.ENVIRONMENTS)
    baseUrl = Words(max_length=300)


def secret():
    return Words(max_length=50000, required=False, allow_null=True, trim_whitespace=False)


class Credentials(Strict):
    password, token, apiKey, clientSecret = secret(), secret(), secret(), secret()
    clientCertificate, clientKey, clientKeyPassword = secret(), secret(), secret()
    headers = Anything(required=False, allow_null=True)

    def validate(self, values):
        if not values:
            raise serializers.ValidationError("Send at least one credential.")
        return values


class Reason(Strict):
    reason = reason()


class Activation(Reason):
    active = YesNo()


class MappingDraft(Strict):
    request, record = Anything(), Anything()
    fields_ = serializers.ListField(child=serializers.JSONField(), max_length=100)
    note = optional(500)

    def get_fields(self):  # `fields` is a name DRF uses itself
        found = super().get_fields()
        found["fields"] = found.pop("fields_")
        return found


class Preview(Strict):
    mapping = serializers.ChoiceField(choices=("draft", "active"), default="draft")
    records = serializers.ListField(child=Anything(), max_length=20, min_length=1, required=False, allow_null=True)


class Assessment(Strict):
    categories = serializers.ListField(child=Category(), min_length=1, max_length=len(CATEGORIES))
    connectionId = serializers.UUIDField(allow_null=True)
    policy = Anything(required=False, allow_null=True)

    def validate(self, values):
        values["categories"] = [key for key in CATEGORIES if key in values["categories"]]
        return values


class SourceChange(Assessment):
    reason = reason()


class PolicyChange(Reason):
    policy = Anything()


class Suspension(Reason):
    suspended = YesNo()


class NewSync(Strict):
    connectionId = serializers.UUIDField()
    category = Category()
    kind = serializers.ChoiceField(choices=("full", "incremental", "single"), default="full")
    externalId = Words(max_length=200, required=False, allow_null=True)
    requestKey = serializers.RegexField(r"^[A-Za-z0-9._:-]{8,100}\Z", required=False, allow_null=True, error_messages={"invalid": "is 8 to 100 letters, numbers, dots, dashes and colons."})
    acceptLosses = YesNo(default=False)

    def validate(self, values):
        if (values["kind"] == "single") != bool(values.get("externalId")):
            raise serializers.ValidationError({"externalId": "goes with kind single, and only with it."})
        return values


class InternalRecord(Reason):
    values = Anything()
    effectiveFrom = Moment(required=False, allow_null=True)
    effectiveTo = Moment(required=False, allow_null=True)


class Match(Strict):
    internalKey = Words(max_length=60, required=False, allow_null=True)
    newProduct = Words(max_length=60, required=False)
    ignored = YesNo(default=False)
    reason = optional(1000)

    def validate(self, values):
        if values.get("newProduct") and values.get("internalKey"):
            raise serializers.ValidationError({"newProduct": "can’t be sent with internalKey."})
        if not values["ignored"] and "internalKey" not in values and "newProduct" not in values:
            raise serializers.ValidationError({"internalKey": "is needed, or newProduct, or ignored."})
        if values["ignored"] and (values.get("internalKey") or values.get("newProduct")):
            raise serializers.ValidationError({"ignored": "means it is matched to nothing."})
        return values


class NewOverride(Reason):
    field = Words(max_length=60)
    value = serializers.JSONField()
    expiresAt = Moment(required=False, allow_null=True)


class VersionDecision(Strict):
    versionIds = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=500)
    decision = serializers.ChoiceField(choices=("approve", "reject"))
    note = reason()


class Resolution(Strict):
    resolution = serializers.ChoiceField(choices=("keep_ours", "use_theirs", "keep_both"))
    note = reason()


class Decision(Strict):
    decision = serializers.ChoiceField(choices=("approve", "reject", "withdraw"))
    note = reason()


class GovernanceChange(Reason):
    policy = Anything()


def flat(errors, path=""):
    """{field: what is wrong}, with the place in a list or an object in its name."""
    if isinstance(errors, dict):
        return {name: words for key, entry in errors.items() for name, words in flat(entry, path if key == "non_field_errors" else f"{path}.{key}" if path else str(key)).items()}
    if isinstance(errors, list) and errors and isinstance(errors[0], (dict, list)):
        return {name: words for entry in errors for name, words in flat(entry, path).items()}
    return {path: str(errors[0] if isinstance(errors, list) else errors)}


def read(serializer, request):
    """What was sent, checked, with only the names that were sent. 400 `invalid_input` says what is wrong, field by field."""
    sent = body(request)
    if not isinstance(sent, dict):
        fail(400, "Send a JSON object.", "invalid_input")
    found = serializer(data=sent)
    if not found.is_valid():
        errors = flat(found.errors)
        name, words = next(iter(errors.items()))
        fail(400, f"{name}: {words}" if name else words, "invalid_input", {"errors": errors})
    return dict(found.validated_data)
