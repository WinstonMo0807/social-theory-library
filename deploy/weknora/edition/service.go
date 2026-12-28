package service

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"reflect"
	"sync"
	"time"

	"github.com/Tencent/WeKnora/internal/application/repository"
	"github.com/Tencent/WeKnora/internal/application/service/retriever"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/google/uuid"
)

type stlSeal struct {
	Binding  struct{ KB, Embedding, Name string }
	Document string
	Access   string
	Count    int
	Hashes   []string
}

type stlCommitter interface {
	STLCommit(context.Context, *types.Knowledge, int64, func([]*types.Chunk) error) error
}

// Only one edition may be in progress. Restarting the process requires
// replay from ordinal zero. No content of completed books accumulates.
var stlPilot struct {
	sync.Mutex
	document string
	complete bool
	chunks   []*types.Chunk
	vectors  map[string][]float32
}

func (seal *stlSeal) decode(kb string, raw []byte) (req types.STLRequest, start int, valid bool) {
	if kb == "" || seal.Binding.KB != kb || seal.Count <= 0 || len(seal.Hashes) != (seal.Count+31)/32+1 {
		return
	}
	sum := sha256.Sum256(raw)
	hash := hex.EncodeToString(sum[:])
	slot := -1
	for i, h := range seal.Hashes {
		if h == hash {
			slot = i
			break
		}
	}
	access := seal.Access
	if access == "" {
		access = "public"
	}
	if slot < 0 || json.Unmarshal(raw, &req) != nil || (access != "public" && access != "registered") || req.Source.Access != access || req.Source.Document != seal.Document ||
		req.Source.Count != seal.Count || req.Title == "" {
		return
	}
	if req.Commit {
		return req, seal.Count, slot == len(seal.Hashes)-1 && len(req.Entries) == 0 && len(req.Vectors) == 0
	}
	start = slot * 32
	if len(req.Entries) != min(32, seal.Count-start) || len(req.Vectors) != len(req.Entries) {
		return
	}
	for i, e := range req.Entries {
		if e.Position.Ordinal != start+i || len(req.Vectors[i]) != 384 {
			return
		}
	}
	valid = true
	return
}

func stlEqual(row, want *types.Chunk, ready bool) bool {
	var a, b types.STLMetadata
	return row != nil && want != nil && row.ID == want.ID && row.TenantID == want.TenantID && row.KnowledgeID == want.KnowledgeID &&
		row.KnowledgeBaseID == want.KnowledgeBaseID && row.ContentRevision == 0 && row.IsEnabled == ready &&
		((ready && row.IndexStatus == "ready") || (!ready && row.IndexStatus == "processing")) && row.ChunkIndex == want.ChunkIndex &&
		row.ChunkType == want.ChunkType && row.SourceContent == want.SourceContent && row.Content == want.Content &&
		row.ContentHash == want.ContentHash && row.PreChunkID == want.PreChunkID && row.NextChunkID == want.NextChunkID &&
		row.StartAt == want.StartAt && row.EndAt == want.EndAt && reflect.DeepEqual(row.SourceLocators, want.SourceLocators) &&
		json.Unmarshal(row.Metadata, &a) == nil && json.Unmarshal(want.Metadata, &b) == nil && reflect.DeepEqual(a, b)
}

func stlBatch(k *types.Knowledge, rows []*types.Chunk, ready bool) (*types.STLIndexCheck, []*types.IndexInfo) {
	op := &types.STLIndexCheck{KnowledgeID: k.ID, KBID: k.KnowledgeBaseID, Chunks: map[string]*types.Chunk{}, ReadOnly: ready}
	infos := make([]*types.IndexInfo, 0, len(rows))
	for _, c := range rows {
		op.Chunks[c.ID] = c
		infos = append(infos, &types.IndexInfo{Content: c.Content, SourceID: c.ID, SourceType: types.ChunkSourceType, ChunkID: c.ID,
			KnowledgeID: k.ID, KnowledgeBaseID: k.KnowledgeBaseID, IsEnabled: ready})
	}
	return op, infos
}

func (s *knowledgeService) ImportSTLEdition(ctx context.Context, kbID string, raw []byte) (out types.STLReceipt, err error) {
	approved, valid := stlApprovals()
	if !valid {
		return out, types.STLStage("configuration")
	}
	sum := sha256.Sum256(raw)
	seal := approved[hex.EncodeToString(sum[:])]
	if seal == nil {
		return out, types.STLStage("binding")
	}
	req, start, valid := seal.decode(kbID, raw)
	if !valid {
		return out, types.STLStage("binding")
	}
	if !stlPilot.TryLock() {
		return out, types.STLStage("busy")
	}
	defer stlPilot.Unlock()
	tenant, ok := types.TenantInfoFromContext(ctx)
	uid, signed := types.UserIDFromContext(ctx)
	if !ok || tenant == nil || tenant.ID != types.MustTenantIDFromContext(ctx) || !signed || uid == "" {
		return out, types.STLStage("caller")
	}
	kb, e := s.kbService.GetKnowledgeBaseByID(ctx, kbID)
	if e != nil || kb == nil || kb.TenantID != tenant.ID || kb.ID != kbID || kb.Name != seal.Binding.Name || kb.CreatorID != uid ||
		kb.Type != "document" || !kb.IsVectorEnabled() || !kb.IsKeywordEnabled() || kb.IsWikiEnabled() || kb.IsGraphEnabled() ||
		kb.SummaryModelID != "" || kb.VectorStoreID != nil || kb.EmbeddingModelID != seal.Binding.Embedding {
		return out, types.STLStage("kb")
	}
	shares, e := s.kbShareService.ListSharesByKnowledgeBase(ctx, kbID, tenant.ID)
	if e != nil || len(shares) != 0 {
		return out, types.STLStage("sharing")
	}
	engine, e := retriever.CreateRetrieveEngineForKB(ctx, s.retrieveEngine, s.ownership, tenant.ID, kb.VectorStoreID)
	if e != nil {
		return out, types.STLStage("engine")
	}
	model, e := s.modelService.GetEmbeddingModel(ctx, kb.EmbeddingModelID)
	if e != nil || model.GetDimensions() != 384 {
		return out, types.STLStage("model")
	}
	parent, e := uuid.Parse(kbID)
	if e != nil {
		return out, types.STLStage("namespace")
	}
	id := uuid.NewSHA1(parent, []byte(req.Source.Document)).String()
	if id != stlPilot.document {
		if start != 0 || (stlPilot.document != "" && !stlPilot.complete) {
			return out, types.STLStage("replay")
		}
		stlPilot.document = id
		stlPilot.complete = false
		stlPilot.chunks = nil
		stlPilot.vectors = nil
	}
	if start > len(stlPilot.chunks) {
		return out, types.STLStage("replay")
	}
	k, e := s.repo.GetKnowledgeByID(ctx, tenant.ID, id)
	if errors.Is(e, repository.ErrKnowledgeNotFound) && start == 0 {
		meta, _ := json.Marshal(req.Source)
		k = &types.Knowledge{ID: id, TenantID: tenant.ID, KnowledgeBaseID: kbID, Title: req.Title, Type: "passage", Channel: types.ChannelAPI,
			ParseStatus: types.ParseStatusProcessing, EnableStatus: "disabled", SummaryStatus: types.SummaryStatusNone, EmbeddingModelID: kb.EmbeddingModelID,
			FileHash: req.Source.FileHash, Metadata: meta, CreatedAt: time.Now(), UpdatedAt: time.Now()}
		if e = s.repo.CreateKnowledge(ctx, k); e != nil {
			return out, types.STLStage("create")
		}
		recordKBActivity(ctx, s.audit, k.TenantID, kbID, types.AuditActionKnowledgeCreated, "knowledge", k.ID, types.AuditOutcomeSuccess,
			map[string]any{"source_type": "passage", "processing_status": k.ParseStatus})
		k, e = s.repo.GetKnowledgeByID(ctx, tenant.ID, id)
	}
	var src types.STLEdition
	if e != nil || k == nil || k.ID != id || k.TenantID != tenant.ID || k.KnowledgeBaseID != kbID || k.Title != req.Title ||
		k.FileHash != req.Source.FileHash || k.Type != "passage" || k.EmbeddingModelID != kb.EmbeddingModelID ||
		json.Unmarshal(k.Metadata, &src) != nil || src != req.Source {
		return out, types.STLStage("document")
	}
	ready := k.ParseStatus == types.ParseStatusCompleted && k.EnableStatus == "enabled"
	if !ready && (k.ParseStatus != types.ParseStatusProcessing || k.EnableStatus != "disabled") {
		return out, types.STLStage("state")
	}
	out = types.STLReceipt{Document: src.Document, Knowledge: id, Start: start, Ready: ready}
	if req.Commit {
		repo, ok := s.repo.(stlCommitter)
		if !ok || len(stlPilot.chunks) != src.Count || len(stlPilot.vectors) != src.Count {
			return out, types.STLStage("incomplete")
		}
		op, infos := stlBatch(k, stlPilot.chunks, ready)
		op.Vectors = stlPilot.vectors
		cost := engine.EstimateStorageSize(ctx, model, infos)
		e = repo.STLCommit(ctx, k, cost, func(rows []*types.Chunk) error {
			if len(rows) != src.Count {
				return types.STLStage("total")
			}
			enable := make(map[string]bool, src.Count)
			for i, row := range rows {
				if !stlEqual(row, stlPilot.chunks[i], ready) || row.ChunkIndex != i || (i > 0 && (row.PreChunkID != rows[i-1].ID || rows[i-1].NextChunkID != row.ID)) {
					return types.STLStage("changed")
				}
				enable[row.ID] = true
			}
			if e := engine.BatchUpdateChunkEnabledStatus(types.WithSTLIndex(ctx, op), enable); e != nil || int(op.Count.Load()) != len(rows) {
				return types.STLStage("activation")
			}
			return nil
		})
		if e != nil {
			return out, e
		}
		out.Ready = true
		out.Verified = src.Count
		stlPilot.complete = true
		return out, nil
	}
	ids := []string{}
	wants := []*types.Chunk{}
	for _, entry := range req.Entries {
		c, e := types.STLBuildChunk(k, src, entry)
		if e != nil {
			return out, types.STLStage("window")
		}
		ids = append(ids, c.ID)
		wants = append(wants, c)
	}
	op, infos := stlBatch(k, wants, ready)
	rows, e := s.chunkRepo.ListChunksByID(ctx, tenant.ID, ids)
	if e == nil && len(rows) == 0 && !ready && start == len(stlPilot.chunks) {
		if e = s.chunkRepo.CreateChunks(ctx, wants); e != nil {
			return out, types.STLStage("insert")
		}
		rows, e = s.chunkRepo.ListChunksByID(ctx, tenant.ID, ids)
	}
	if e != nil || len(rows) != len(ids) {
		return out, types.STLStage("partial")
	}
	for _, row := range rows {
		if !stlEqual(row, op.Chunks[row.ID], ready) {
			return out, types.STLStage("readback")
		}
	}
	if e = engine.BatchIndexVectors(types.WithSTLIndex(ctx, op), model, infos, req.Vectors); e != nil {
		return out, types.STLStage("points")
	}
	if int(op.Count.Load()) != len(ids) {
		return out, types.STLStage("unverified")
	}
	if start == len(stlPilot.chunks) {
		if start == 0 {
			stlPilot.vectors = make(map[string][]float32, src.Count)
		}
		stlPilot.chunks = append(stlPilot.chunks, wants...)
		for i, key := range ids {
			stlPilot.vectors[key] = req.Vectors[i]
		}
	}
	out.Count = len(ids)
	out.Verified = len(ids)
	return out, nil
}
