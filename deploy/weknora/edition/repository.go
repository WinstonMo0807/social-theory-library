package repository

import (
	"bytes"
	"context"
	"github.com/Tencent/WeKnora/internal/types"
	"gorm.io/gorm"
	"gorm.io/gorm/clause"
	"time"
)

// The external point store is not transactional with Postgres. On ambiguity
// leave SQL disabled and allow a verified replay of the sealed edition.
func (r *knowledgeRepository) STLCommit(ctx context.Context, k *types.Knowledge, cost int64, activate func([]*types.Chunk) error) error {
	return r.db.WithContext(ctx).Transaction(func(tx *gorm.DB) error {
		lock := clause.Locking{Strength: "UPDATE"}
		var tenant types.Tenant
		if err := tx.Clauses(lock).First(&tenant, "id = ?", k.TenantID).Error; err != nil {
			return types.STLStage("tenant")
		}
		var current types.Knowledge
		if err := tx.Clauses(lock).First(&current, "tenant_id = ? AND knowledge_base_id = ? AND id = ?", k.TenantID, k.KnowledgeBaseID, k.ID).Error; err != nil ||
			current.FileHash != k.FileHash || current.Title != k.Title || current.Type != k.Type || current.EmbeddingModelID != k.EmbeddingModelID ||
			current.ParseStatus != k.ParseStatus || current.EnableStatus != k.EnableStatus || !bytes.Equal(current.Metadata, k.Metadata) ||
			current.StorageSize != k.StorageSize || current.SummaryStatus != types.SummaryStatusNone {
			return types.STLStage("document_lock")
		}
		ready := current.ParseStatus == types.ParseStatusCompleted
		if cost <= 0 || (ready && current.StorageSize != cost) || (!ready && (current.StorageSize != 0 ||
			(tenant.StorageQuota > 0 && cost > tenant.StorageQuota-tenant.StorageUsed))) {
			return types.STLStage("quota")
		}
		var rows []*types.Chunk
		scope := "tenant_id = ? AND knowledge_base_id = ? AND knowledge_id = ?"
		if err := tx.Clauses(lock).Where(scope, k.TenantID, k.KnowledgeBaseID, k.ID).Order("chunk_index ASC").Find(&rows).Error; err != nil {
			return types.STLStage("lock")
		}
		if err := activate(rows); err != nil {
			return err
		}
		if ready {
			return nil
		}
		now := time.Now()
		result := tx.Model(&types.Chunk{}).Where(scope, k.TenantID, k.KnowledgeBaseID, k.ID).
			Where("content_revision = 0 AND is_enabled = ? AND index_status = ?", false, "processing").
			Updates(map[string]any{"is_enabled": true, "index_status": "ready", "updated_at": now})
		if result.Error != nil || result.RowsAffected != int64(len(rows)) {
			return types.STLStage("enable_rows")
		}
		result = tx.Model(&types.Knowledge{}).Where("tenant_id = ? AND id = ? AND parse_status = ? AND enable_status = ?", k.TenantID, k.ID, types.ParseStatusProcessing, "disabled").
			Updates(map[string]any{"enable_status": "enabled", "parse_status": types.ParseStatusCompleted, "summary_status": types.SummaryStatusNone,
				"storage_size": cost, "processed_at": now, "updated_at": now})
		if result.Error != nil || result.RowsAffected != 1 {
			return types.STLStage("enable_document")
		}
		result = tx.Model(&types.Tenant{}).Where("id = ? AND storage_used = ?", tenant.ID, tenant.StorageUsed).UpdateColumn("storage_used", tenant.StorageUsed+cost)
		if result.Error != nil || result.RowsAffected != 1 {
			return types.STLStage("meter")
		}
		return nil
	})
}
