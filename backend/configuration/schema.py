"""OpenAPI components for the configuration endpoints, named as in
``backend/contract/fragments/settings-admin.openapi.yaml``."""

from drf_spectacular.utils import OpenApiParameter, OpenApiResponse
from rest_framework import serializers

ERROR = {"$ref": "#/components/schemas/Error"}
OK = {"$ref": "#/components/schemas/Ok"}


def error(description: str) -> OpenApiResponse:
    return OpenApiResponse(response=ERROR, description=description)


UNAUTHENTICATED = error("Not signed in (`unauthenticated`).")
SERVER_ERROR = error("Unexpected failure (`server_error`).")

KIND = OpenApiParameter(
    "kind",
    str,
    OpenApiParameter.PATH,
    enum=["terms", "privacy"],
    description="LEGAL_KINDS. Anything else -> 404 not_found ('Unknown document.').",
)


class SettingsLegalPublicSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["terms", "privacy"])
    version = serializers.IntegerField()
    title = serializers.CharField()
    body = serializers.CharField(help_text='Markdown-ish text ("## " headings, "- " bullets).')
    publishedAt = serializers.DateTimeField(allow_null=True)


class SettingsLegalDocumentSerializer(serializers.Serializer):
    """A legal_documents row (camelCase)."""

    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=["terms", "privacy"])
    version = serializers.IntegerField(allow_null=True, help_text="null for a draft.")
    status = serializers.ChoiceField(choices=["draft", "published", "archived"])
    title = serializers.CharField()
    body = serializers.CharField()
    publishedBy = serializers.UUIDField(allow_null=True)
    publishedAt = serializers.DateTimeField(allow_null=True)
    createdAt = serializers.DateTimeField()
    updatedAt = serializers.DateTimeField()


class SettingsLegalHistoryEntrySerializer(serializers.Serializer):
    id = serializers.UUIDField()
    version = serializers.IntegerField()
    status = serializers.ChoiceField(choices=["published", "archived"])
    title = serializers.CharField()
    publishedAt = serializers.DateTimeField(allow_null=True)


class SettingsLegalAdminResponseSerializer(serializers.Serializer):
    published = SettingsLegalDocumentSerializer()
    draft = SettingsLegalDocumentSerializer(allow_null=True)
    history = SettingsLegalHistoryEntrySerializer(many=True, help_text="Non-draft versions, newest first.")
    placeholder = serializers.BooleanField()


class SettingsLegalDraftRequestSerializer(serializers.Serializer):
    title = serializers.CharField(min_length=3, max_length=200, help_text="Trimmed, cut to 200, then must be >= 3.")
    body = serializers.CharField(min_length=20, max_length=50000, help_text="Trimmed, cut to 50000, then must be >= 20.")


class LegalDraftResponseSerializer(serializers.Serializer):
    draft = SettingsLegalDocumentSerializer()


class LegalPublishResponseSerializer(serializers.Serializer):
    published = SettingsLegalDocumentSerializer()


class BrandingContactSerializer(serializers.Serializer):
    address = serializers.CharField(allow_blank=True)
    phone = serializers.CharField(allow_blank=True)
    email = serializers.CharField(allow_blank=True)
    website = serializers.CharField(allow_blank=True)


class BrandingThemeSerializer(serializers.Serializer):
    """normaliseTheme output (src/config/theme.js). The browser derives CSS tokens from it."""

    colour = serializers.RegexField(r"^#[0-9a-f]{6}$", default="#1b4f72")
    sidebar = serializers.ChoiceField(choices=["brand", "neutral"], default="brand")
    radius = serializers.ChoiceField(choices=["sharp", "rounded", "soft"], default="rounded")
    font = serializers.ChoiceField(choices=["inter", "manrope", "plex", "serif", "system"], default="inter")


class BrandingPublicSerializer(serializers.Serializer):
    name = serializers.CharField(help_text='Saved name, or "Loan Origination" when blank.')
    logoUrl = serializers.CharField(
        allow_null=True,
        help_text="`/api/v1/branding/logo?v=<encodeURIComponent(logo.version)>`, or null for the bundled logo.",
    )
    contact = BrandingContactSerializer()
    theme = BrandingThemeSerializer()


class BrandingLogoChangeResponseSerializer(serializers.Serializer):
    branding = BrandingPublicSerializer()


class SettingsCustomerOptionsSerializer(serializers.Serializer):
    """Key `customerOptions`. Each: anything but false is true. Extra stored keys pass through."""

    helpWithFinishing = serializers.BooleanField(default=True)
    verifyAtStart = serializers.BooleanField(default=True)
    prefillFromLastLoan = serializers.BooleanField(default=True)
    assistedConsentCode = serializers.BooleanField(default=True)


LOGO_UPLOAD_REQUEST = {
    "multipart/form-data": {
        "type": "object",
        "required": ["file"],
        "properties": {"file": {"type": "string", "format": "binary"}},
    }
}

LOGO_IMAGE = {
    "type": "string",
    "format": "binary",
}
