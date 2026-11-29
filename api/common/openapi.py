"""Expose the editor-account header enforced by the serving view."""
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.utils import OpenApiParameter


class LibraryAutoSchema(AutoSchema):
    def get_override_parameters(self):
        from catalog.editorial_read import AdminPrivateResponseMixin
        from common.permissions import RequiresCapability

        parameters = super().get_override_parameters()
        required = self.method in getattr(self.view, "editor_owner_methods", ())
        accepts_header = isinstance(self.view, AdminPrivateResponseMixin) or any(
            isinstance(permission, RequiresCapability) for permission in self.view.get_permissions()
        )
        if not required and not accepts_header:
            return parameters
        return [*parameters, OpenApiParameter(
            "X-Editor-Owner", str, location=OpenApiParameter.HEADER, required=required,
            description="提交当前登录编辑账户的 ID，以校验请求所属账户。",
        )]
