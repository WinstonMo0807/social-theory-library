package handler

import (
	"context"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/gin-gonic/gin"
	"io"
	"net/http"
)

type stlImporter interface {
	ImportSTLEdition(context.Context, string, []byte) (types.STLReceipt, error)
}

func (h *KnowledgeHandler) ImportSTLEdition(c *gin.Context) {
	_, kb, tenant, permission, err := h.validateKnowledgeBaseAccess(c)
	if err != nil {
		c.Error(err)
		return
	}
	ctx := c.Request.Context()
	uid, ok := types.UserIDFromContext(ctx)
	_, key := types.AuditAPIKeyFromContext(ctx)
	if !ok || uid == "" || key || permission != types.OrgRoleAdmin || tenant != types.MustTenantIDFromContext(ctx) {
		c.AbortWithStatus(http.StatusForbidden)
		return
	}
	imp, ok := h.kgService.(stlImporter)
	if !ok {
		c.AbortWithStatus(http.StatusServiceUnavailable)
		return
	}
	if c.ContentType() != "application/json" {
		c.AbortWithStatus(http.StatusUnsupportedMediaType)
		return
	}
	raw, err := io.ReadAll(http.MaxBytesReader(c.Writer, c.Request.Body, 512*1024))
	if err != nil {
		c.AbortWithStatus(http.StatusBadRequest)
		return
	}
	receipt, err := imp.ImportSTLEdition(types.WithExecutionTenant(ctx, tenant), kb, raw)
	if err != nil {
		// Only expose a fixed stage code. Never return database, model or payload errors.
		code := "rejected"
		if stage, ok := err.(types.STLStage); ok {
			code = string(stage)
		}
		c.JSON(http.StatusConflict, gin.H{"success": false, "stage": code})
		return
	}
	c.JSON(http.StatusOK, gin.H{"success": true, "data": receipt})
}
