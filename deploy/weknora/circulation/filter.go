// Optional, isolated projection for STL's sealed editions. This never grants access.
// Keep upstream tenant/KB authorization and query filters. An empty intersection
// must not become an unconstrained KnowledgeIDs query.
package service

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"io"
	"os"
	"sort"
	"time"

	"github.com/Tencent/WeKnora/internal/types"
)

var errSTLProjection = errors.New("STL source availability changed; repeat the source check")

type stlView struct {
	Shelf   string
	Epoch   int64
	Expires int64
	Active  []string
}

type stlSelection struct {
	allowed map[string]string
	version [32]byte
}

func stlCurrent() (stlView, [32]byte, error) {
	var view stlView
	var hash [32]byte
	meta, err := os.Lstat(stlHead)
	if err != nil || !meta.Mode().IsRegular() || meta.Mode().Perm()&0077 != 0 || meta.Size() > 16384 {
		return view, hash, errSTLProjection
	}
	f, err := os.Open(stlHead)
	if err != nil {
		return view, hash, errSTLProjection
	}
	defer f.Close()
	now, err := f.Stat()
	if err != nil || !os.SameFile(now, meta) {
		return view, hash, errSTLProjection
	}
	data, err := io.ReadAll(io.LimitReader(f, 16385))
	if err != nil || int64(len(data)) != meta.Size() {
		return view, hash, errSTLProjection
	}
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	if decoder.Decode(&view) != nil || decoder.Decode(&struct{}{}) != io.EOF {
		return view, hash, errSTLProjection
	}
	// Enforce the writer's canonical form, including absence of duplicate keys.
	canonical, err := json.Marshal(view)
	at := time.Now().UnixNano()
	if err != nil || !bytes.Equal(canonical, data) || view.Shelf != stlShelf || view.Epoch <= 0 ||
		view.Epoch > at || view.Expires <= at || view.Expires-view.Epoch > int64(90*time.Second) ||
		view.Active == nil || !sort.StringsAreSorted(view.Active) {
		return view, hash, errSTLProjection
	}
	for i, doc := range view.Active {
		if stlDocuments[doc] == "" || (i > 0 && doc == view.Active[i-1]) {
			return view, hash, errSTLProjection
		}
	}
	return view, sha256.Sum256(data), nil
}

func stlRestrict(id string, params *types.SearchParams) (*stlSelection, error) {
	kbs := params.KnowledgeBaseIDs
	if len(kbs) == 0 {
		kbs = []string{id}
	}
	managed := make(map[string]bool)
	for _, kb := range stlDocuments {
		managed[kb] = true
	}
	protected := managed[id]
	selected := make(map[string]bool)
	for _, kb := range kbs {
		protected = protected || managed[kb]
		selected[kb] = true
	}
	requested := make(map[string]bool)
	for _, doc := range params.KnowledgeIDs {
		protected = protected || stlDocuments[doc] != ""
		requested[doc] = true
	}
	if !protected {
		return nil, nil
	}
	for kb := range selected {
		if !managed[kb] {
			return nil, errSTLProjection
		}
	}
	view, hash, err := stlCurrent()
	if err != nil {
		return nil, err
	}
	gate := &stlSelection{allowed: map[string]string{}, version: hash}
	filtered := make([]string, 0, len(view.Active))
	for _, doc := range view.Active {
		kb := stlDocuments[doc]
		if selected[kb] && (len(requested) == 0 || requested[doc]) {
			filtered = append(filtered, doc)
			gate.allowed[doc] = kb
		}
	}
	params.KnowledgeIDs = filtered
	return gate, nil
}

func (gate *stlSelection) empty() bool {
	return gate != nil && len(gate.allowed) == 0
}

func (gate *stlSelection) verify(rows []*types.SearchResult) error {
	if gate == nil {
		return nil
	}
	_, hash, err := stlCurrent()
	if err != nil || hash != gate.version {
		return errSTLProjection
	}
	queue := append([]*types.SearchResult{}, rows...)
	seen := map[*types.SearchResult]bool{}
	for len(queue) > 0 {
		r := queue[0]
		queue = queue[1:]
		if seen[r] {
			continue
		}
		if r == nil || r.KnowledgeBaseID == "" || gate.allowed[r.KnowledgeID] != r.KnowledgeBaseID || r.ContentRevision != 0 {
			return errSTLProjection
		}
		seen[r] = true
		queue = append(queue, r.CitationSources...)
	}
	return nil
}

func (s *knowledgeBaseService) HybridSearch(ctx context.Context, id string, params types.SearchParams) ([]*types.SearchResult, error) {
	gate, err := stlRestrict(id, &params)
	if err != nil || gate.empty() {
		return nil, err
	}
	rows, err := s.stlHybrid(ctx, id, params)
	if err != nil {
		return nil, err
	}
	if err = gate.verify(rows); err != nil {
		return nil, err
	}
	return rows, nil
}

func (s *knowledgeBaseService) HybridSearchWithRerank(ctx context.Context, id string, params types.SearchParams) (*types.RetrievalResult, error) {
	gate, err := stlRestrict(id, &params)
	if err != nil {
		return nil, err
	}
	if gate.empty() {
		return &types.RetrievalResult{}, nil
	}
	result, err := s.stlRanked(ctx, id, params, gate)
	if err != nil || result == nil {
		return result, err
	}
	if err = gate.verify(result.Results); err != nil {
		return nil, err
	}
	return result, nil
}
