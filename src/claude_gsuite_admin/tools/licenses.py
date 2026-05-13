"""Google Workspace License Management Tools (Enterprise License Manager API).

Uses the licensing.googleapis.com API to inspect and manage SKU assignments
per user across Workspace products (Google-Apps, Google-Drive-storage,
Google-Vault, Cloud-Identity, etc.).
"""

import logging
from typing import Any, Dict, List, Sequence

from mcp.types import Tool, TextContent

from ..core.tool_handler import AdminToolHandler, USER_ID_ARG
from ..core.exceptions import ValidationError


logger = logging.getLogger(__name__)


# Product → human-readable label. Keep narrow; user can pass any product_id explicitly.
KNOWN_PRODUCTS: Dict[str, str] = {
    "Google-Apps": "Google Workspace",
    "Google-Drive-storage": "Google Drive Storage",
    "Google-Vault": "Google Vault",
    "Google-Coordinate": "Google Coordinate",
    "Google-Chrome-Device-Management": "Chrome Device Management",
    "101001": "Cloud Identity",
    "101005": "Cloud Identity Premium",
    "101031": "Google Workspace (modern SKUs)",
    "101033": "Google Voice",
    "101034": "AppSheet",
    "101037": "Gemini",
}

# Common Workspace SKUs under product "Google-Apps" + "101031". The Licensing API
# requires a (product, sku) pair for listForProductAndSku; for a tenant-wide sweep
# we iterate these. Legacy + modern SKUs included.
WORKSPACE_SKUS: List[Dict[str, str]] = [
    # Legacy G Suite SKUs (product "Google-Apps")
    {"product_id": "Google-Apps", "sku_id": "Google-Apps-For-Business", "name": "G Suite Basic"},
    {"product_id": "Google-Apps", "sku_id": "Google-Apps-Unlimited", "name": "G Suite Business"},
    {"product_id": "Google-Apps", "sku_id": "Google-Apps-Lite", "name": "G Suite Lite"},
    {"product_id": "Google-Apps", "sku_id": "Google-Apps-For-Postini", "name": "G Suite Postini"},
    # Modern Workspace SKUs (product "101031")
    {"product_id": "101031", "sku_id": "1010020027", "name": "Workspace Business Starter"},
    {"product_id": "101031", "sku_id": "1010020028", "name": "Workspace Business Standard"},
    {"product_id": "101031", "sku_id": "1010020025", "name": "Workspace Business Plus"},
    {"product_id": "101031", "sku_id": "1010020026", "name": "Workspace Enterprise Standard"},
    {"product_id": "101031", "sku_id": "1010020020", "name": "Workspace Enterprise Plus"},
    {"product_id": "101031", "sku_id": "1010020029", "name": "Workspace Enterprise Starter"},
    {"product_id": "101031", "sku_id": "1010020030", "name": "Workspace Frontline Starter"},
    {"product_id": "101031", "sku_id": "1010020031", "name": "Workspace Frontline Standard"},
    {"product_id": "101031", "sku_id": "1010020032", "name": "Workspace Business Plus (annual)"},
    # Vault / Drive storage
    {"product_id": "Google-Vault", "sku_id": "Google-Vault", "name": "Vault"},
    {"product_id": "Google-Vault", "sku_id": "Google-Vault-Former-Employee", "name": "Vault (Former Employee)"},
    {"product_id": "Google-Drive-storage", "sku_id": "Google-Drive-storage-20GB", "name": "Drive Storage 20GB"},
    {"product_id": "Google-Drive-storage", "sku_id": "Google-Drive-storage-50GB", "name": "Drive Storage 50GB"},
    {"product_id": "Google-Drive-storage", "sku_id": "Google-Drive-storage-200GB", "name": "Drive Storage 200GB"},
    # Cloud Identity
    {"product_id": "101001", "sku_id": "1010010001", "name": "Cloud Identity Free"},
    {"product_id": "101005", "sku_id": "1010050001", "name": "Cloud Identity Premium"},
    # Gemini / AppSheet / Voice (common modern SKUs)
    {"product_id": "101037", "sku_id": "1010370001", "name": "Gemini Business"},
    {"product_id": "101037", "sku_id": "1010370002", "name": "Gemini Enterprise"},
]


def _get_licensing_service(handler: AdminToolHandler, user_id: str):
    """Return an authenticated Enterprise License Manager API client."""
    return handler.get_authenticated_service(user_id, "licensing", "v1")


def _paginate_list(request_builder) -> List[Dict[str, Any]]:
    """Paginate through a licensing API listForProduct[AndSku] call."""
    items: List[Dict[str, Any]] = []
    page_token = None
    while True:
        kwargs = {"maxResults": 1000}
        if page_token:
            kwargs["pageToken"] = page_token
        resp = request_builder(**kwargs).execute()
        items.extend(resp.get("items", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


class ListLicensesForProductHandler(AdminToolHandler):
    """List all license assignments for a given product across the customer."""

    def __init__(self):
        super().__init__("mcp__gsuite_admin__list_licenses_for_product")

    def get_tool_description(self) -> Tool:
        return Tool(
            name=self.name,
            description=(
                "List all license assignments for a Google Workspace product "
                "(e.g. 'Google-Apps', '101031', 'Google-Vault'). Returns one "
                "entry per user with their assigned SKU."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    USER_ID_ARG: {"type": "string", "description": "Admin email"},
                    "product_id": {
                        "type": "string",
                        "description": "Product ID (e.g. 'Google-Apps', '101031', 'Google-Vault')",
                    },
                    "customer_id": {
                        "type": "string",
                        "description": "Customer ID or primary domain (default: primary domain inferred by API for 'my_customer' is not supported here — pass domain like 'amanthos.com')",
                    },
                },
                "required": [USER_ID_ARG, "product_id", "customer_id"],
            },
        )

    def run_tool(self, args: Dict[str, Any]) -> Sequence[TextContent]:
        user_id = self.validate_user_id(args)
        self.validate_required_args(args, ["product_id", "customer_id"])
        product_id = args["product_id"]
        customer_id = args["customer_id"]

        try:
            service = _get_licensing_service(self, user_id)
            items = _paginate_list(
                lambda **kw: service.licenseAssignments().listForProduct(
                    productId=product_id, customerId=customer_id, **kw
                )
            )
        except Exception as e:
            self.handle_google_api_error(e, "list licenses for product")

        if not items:
            return [TextContent(type="text", text=f"No license assignments found for product '{product_id}'.")]

        lines = [f"License assignments for product '{product_id}' ({len(items)} total):\n"]
        for i, it in enumerate(items, 1):
            lines.append(
                f"{i}. {it.get('userId', '?')} → SKU {it.get('skuName') or it.get('skuId', '?')}"
            )
        return [TextContent(type="text", text="\n".join(lines))]


class ListLicensesForSkuHandler(AdminToolHandler):
    """List all license assignments for a specific SKU."""

    def __init__(self):
        super().__init__("mcp__gsuite_admin__list_licenses_for_sku")

    def get_tool_description(self) -> Tool:
        return Tool(
            name=self.name,
            description="List all users assigned a specific SKU within a product.",
            inputSchema={
                "type": "object",
                "properties": {
                    USER_ID_ARG: {"type": "string", "description": "Admin email"},
                    "product_id": {"type": "string"},
                    "sku_id": {"type": "string"},
                    "customer_id": {"type": "string", "description": "Primary domain, e.g. 'amanthos.com'"},
                },
                "required": [USER_ID_ARG, "product_id", "sku_id", "customer_id"],
            },
        )

    def run_tool(self, args: Dict[str, Any]) -> Sequence[TextContent]:
        user_id = self.validate_user_id(args)
        self.validate_required_args(args, ["product_id", "sku_id", "customer_id"])
        product_id = args["product_id"]
        sku_id = args["sku_id"]
        customer_id = args["customer_id"]

        try:
            service = _get_licensing_service(self, user_id)
            items = _paginate_list(
                lambda **kw: service.licenseAssignments().listForProductAndSku(
                    productId=product_id, skuId=sku_id, customerId=customer_id, **kw
                )
            )
        except Exception as e:
            self.handle_google_api_error(e, "list licenses for SKU")

        if not items:
            return [TextContent(type="text", text=f"No assignments for SKU {sku_id}.")]

        lines = [f"SKU {sku_id} — {len(items)} assigned user(s):\n"]
        for i, it in enumerate(items, 1):
            lines.append(f"{i}. {it.get('userId', '?')}")
        return [TextContent(type="text", text="\n".join(lines))]


class GetLicenseHandler(AdminToolHandler):
    """Get a single user's license assignment for a product/SKU."""

    def __init__(self):
        super().__init__("mcp__gsuite_admin__get_license")

    def get_tool_description(self) -> Tool:
        return Tool(
            name=self.name,
            description="Get a specific user's license assignment for a product+SKU pair.",
            inputSchema={
                "type": "object",
                "properties": {
                    USER_ID_ARG: {"type": "string", "description": "Admin email"},
                    "product_id": {"type": "string"},
                    "sku_id": {"type": "string"},
                    "target_user": {"type": "string", "description": "Email of the user to query"},
                },
                "required": [USER_ID_ARG, "product_id", "sku_id", "target_user"],
            },
        )

    def run_tool(self, args: Dict[str, Any]) -> Sequence[TextContent]:
        user_id = self.validate_user_id(args)
        self.validate_required_args(args, ["product_id", "sku_id", "target_user"])
        try:
            service = _get_licensing_service(self, user_id)
            resp = service.licenseAssignments().get(
                productId=args["product_id"],
                skuId=args["sku_id"],
                userId=args["target_user"],
            ).execute()
        except Exception as e:
            self.handle_google_api_error(e, "get license")

        return [TextContent(
            type="text",
            text=(
                f"License for {resp.get('userId')}:\n"
                f"  productId: {resp.get('productId')}\n"
                f"  productName: {resp.get('productName')}\n"
                f"  skuId: {resp.get('skuId')}\n"
                f"  skuName: {resp.get('skuName')}\n"
            ),
        )]


class AssignLicenseHandler(AdminToolHandler):
    """Assign a license to a user (insert)."""

    def __init__(self):
        super().__init__("mcp__gsuite_admin__assign_license")

    def get_tool_description(self) -> Tool:
        return Tool(
            name=self.name,
            description="Assign a SKU license to a user (Licensing API insert).",
            inputSchema={
                "type": "object",
                "properties": {
                    USER_ID_ARG: {"type": "string"},
                    "product_id": {"type": "string"},
                    "sku_id": {"type": "string"},
                    "target_user": {"type": "string", "description": "Email of user to license"},
                },
                "required": [USER_ID_ARG, "product_id", "sku_id", "target_user"],
            },
        )

    def run_tool(self, args: Dict[str, Any]) -> Sequence[TextContent]:
        user_id = self.validate_user_id(args)
        self.validate_required_args(args, ["product_id", "sku_id", "target_user"])
        try:
            service = _get_licensing_service(self, user_id)
            resp = service.licenseAssignments().insert(
                productId=args["product_id"],
                skuId=args["sku_id"],
                body={"userId": args["target_user"]},
            ).execute()
        except Exception as e:
            self.handle_google_api_error(e, "assign license")

        return [TextContent(
            type="text",
            text=f"✅ Assigned {resp.get('skuName')} to {resp.get('userId')}",
        )]


class ReassignLicenseHandler(AdminToolHandler):
    """Reassign a user from one SKU to another within the same product (patch)."""

    def __init__(self):
        super().__init__("mcp__gsuite_admin__reassign_license")

    def get_tool_description(self) -> Tool:
        return Tool(
            name=self.name,
            description=(
                "Move a user from one SKU to another within the same product "
                "(Licensing API patch). product_id and current sku_id identify "
                "the existing assignment; new_sku_id is the target."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    USER_ID_ARG: {"type": "string"},
                    "product_id": {"type": "string"},
                    "sku_id": {"type": "string", "description": "Current SKU the user holds"},
                    "new_sku_id": {"type": "string", "description": "New SKU to move them to"},
                    "target_user": {"type": "string"},
                },
                "required": [USER_ID_ARG, "product_id", "sku_id", "new_sku_id", "target_user"],
            },
        )

    def run_tool(self, args: Dict[str, Any]) -> Sequence[TextContent]:
        user_id = self.validate_user_id(args)
        self.validate_required_args(args, ["product_id", "sku_id", "new_sku_id", "target_user"])
        try:
            service = _get_licensing_service(self, user_id)
            resp = service.licenseAssignments().patch(
                productId=args["product_id"],
                skuId=args["sku_id"],
                userId=args["target_user"],
                body={"skuId": args["new_sku_id"]},
            ).execute()
        except Exception as e:
            self.handle_google_api_error(e, "reassign license")

        return [TextContent(
            type="text",
            text=f"✅ Reassigned {resp.get('userId')} → {resp.get('skuName')}",
        )]


class DeleteLicenseHandler(AdminToolHandler):
    """Remove a license assignment from a user."""

    def __init__(self):
        super().__init__("mcp__gsuite_admin__delete_license")

    def get_tool_description(self) -> Tool:
        return Tool(
            name=self.name,
            description="Revoke a user's SKU license assignment (Licensing API delete).",
            inputSchema={
                "type": "object",
                "properties": {
                    USER_ID_ARG: {"type": "string"},
                    "product_id": {"type": "string"},
                    "sku_id": {"type": "string"},
                    "target_user": {"type": "string"},
                    "confirm": {"type": "boolean", "description": "Must be true"},
                },
                "required": [USER_ID_ARG, "product_id", "sku_id", "target_user", "confirm"],
            },
        )

    def run_tool(self, args: Dict[str, Any]) -> Sequence[TextContent]:
        user_id = self.validate_user_id(args)
        self.validate_required_args(args, ["product_id", "sku_id", "target_user", "confirm"])
        if not args.get("confirm"):
            raise ValidationError("confirm must be true to delete a license assignment")
        try:
            service = _get_licensing_service(self, user_id)
            service.licenseAssignments().delete(
                productId=args["product_id"],
                skuId=args["sku_id"],
                userId=args["target_user"],
            ).execute()
        except Exception as e:
            self.handle_google_api_error(e, "delete license")

        return [TextContent(
            type="text",
            text=f"✅ Removed SKU {args['sku_id']} from {args['target_user']}",
        )]


class LicenseSummaryHandler(AdminToolHandler):
    """Tenant-wide SKU summary: counts of assignments per product across known products."""

    def __init__(self):
        super().__init__("mcp__gsuite_admin__license_summary")

    def get_tool_description(self) -> Tool:
        return Tool(
            name=self.name,
            description=(
                "Tenant-wide license overview: lists assignment counts per product "
                "across known Workspace products (Google-Apps, 101031, Google-Vault, "
                "Google-Drive-storage, Cloud Identity, Gemini). Pass primary domain "
                "as customer_id (e.g. 'amanthos.com'). Use list_licenses_for_product "
                "for the per-user breakdown."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    USER_ID_ARG: {"type": "string"},
                    "customer_id": {"type": "string", "description": "Primary domain, e.g. 'amanthos.com'"},
                    "products": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional product IDs to probe (default: all KNOWN_PRODUCTS)",
                    },
                },
                "required": [USER_ID_ARG, "customer_id"],
            },
        )

    def run_tool(self, args: Dict[str, Any]) -> Sequence[TextContent]:
        user_id = self.validate_user_id(args)
        self.validate_required_args(args, ["customer_id"])
        customer_id = args["customer_id"]
        products = args.get("products") or list(KNOWN_PRODUCTS.keys())

        service = _get_licensing_service(self, user_id)

        lines = [f"📊 License summary for customer '{customer_id}':\n"]
        grand_total = 0
        per_sku_counts: Dict[str, int] = {}

        for product_id in products:
            try:
                items = _paginate_list(
                    lambda **kw: service.licenseAssignments().listForProduct(
                        productId=product_id, customerId=customer_id, **kw
                    )
                )
            except Exception as e:
                lines.append(f"  • {product_id} ({KNOWN_PRODUCTS.get(product_id, '?')}): error — {e}")
                continue

            if not items:
                continue

            grand_total += len(items)
            label = KNOWN_PRODUCTS.get(product_id, product_id)
            lines.append(f"  • {label} [{product_id}]: {len(items)} assignment(s)")

            for it in items:
                key = f"{it.get('skuName') or it.get('skuId')} ({it.get('skuId')})"
                per_sku_counts[key] = per_sku_counts.get(key, 0) + 1

        if grand_total == 0:
            return [TextContent(
                type="text",
                text=(
                    f"No license assignments found across probed products for customer '{customer_id}'.\n"
                    "Note: Licensing API requires the primary domain as customer_id "
                    "(e.g. 'amanthos.com'), NOT 'my_customer'. Also verify that the "
                    "'apps.licensing' scope was granted during OAuth."
                ),
            )]

        lines.append(f"\nTotal assignments: {grand_total}\n\nBreakdown by SKU:")
        for sku, count in sorted(per_sku_counts.items(), key=lambda x: -x[1]):
            lines.append(f"  - {sku}: {count}")

        return [TextContent(type="text", text="\n".join(lines))]


LICENSE_HANDLERS = [
    ListLicensesForProductHandler(),
    ListLicensesForSkuHandler(),
    GetLicenseHandler(),
    AssignLicenseHandler(),
    ReassignLicenseHandler(),
    DeleteLicenseHandler(),
    LicenseSummaryHandler(),
]
