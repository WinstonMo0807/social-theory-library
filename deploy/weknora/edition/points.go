package qdrant

import (
	"context"
	"errors"
	"math"
	"slices"

	"github.com/Tencent/WeKnora/internal/types"
	"github.com/google/uuid"
	q "github.com/qdrant/go-client/qdrant"
	"google.golang.org/protobuf/proto"
)

var errSTLPoint = errors.New("edition point mismatch")

func stlPointID(id string) string {
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte("stl-edition-v1/"+id)).String()
}

func stlVectorOK(actual *q.VectorsOutput, expected []float32) bool {
	vec := actual.GetVector()
	data := vec.GetData()
	if len(data) == 0 {
		data = vec.GetDense().GetData()
	}
	if len(data) != 384 {
		return false
	}
	norm := 0.0
	for _, x := range data {
		norm += float64(x) * float64(x)
	}
	if !(norm >= 0.995 && norm <= 1.005) {
		return false
	}
	if expected == nil {
		return true
	}
	if len(expected) != len(data) {
		return false
	}
	norm = 0
	for _, x := range expected {
		norm += float64(x) * float64(x)
	}
	if !(norm >= 0.995 && norm <= 1.005) {
		return false
	}
	for i, x := range expected {
		if math.Abs(float64(data[i])-float64(x)/math.Sqrt(norm)) > 0.00001 {
			return false
		}
	}
	return true
}

func stlPayload(c *types.Chunk, enabled bool) map[string]*q.Value {
	return createPayload(&QdrantVectorEmbedding{Content: c.Content, ChunkID: c.ID, KnowledgeID: c.KnowledgeID,
		KnowledgeBaseID: c.KnowledgeBaseID, SourceID: c.ID, SourceType: int(types.ChunkSourceType), IsEnabled: enabled})
}

// Read the full tuple before deciding whether to append. A retry cannot
// overwrite a conflicting point, even when its key is already present.
func (r *qdrantRepository) stlRead(ctx context.Context, op *types.STLIndexCheck, ids []string,
	vectors map[string][]float32, allowEnabled bool) (map[string]bool, error) {
	wanted := map[string]string{}
	keys := make([]*q.PointId, 0, len(ids))
	for _, id := range ids {
		c := op.Chunks[id]
		if c == nil || c.KnowledgeID != op.KnowledgeID || c.KnowledgeBaseID != op.KBID {
			return nil, errSTLPoint
		}
		p := stlPointID(id)
		wanted[p] = id
		keys = append(keys, q.NewID(p))
	}
	if len(wanted) != len(ids) {
		return nil, errSTLPoint
	}
	points, err := r.client.Get(ctx, &q.GetPoints{CollectionName: r.getCollectionName(384), Ids: keys,
		WithPayload: q.NewWithPayload(true), WithVectors: q.NewWithVectors(true)})
	if err != nil {
		return nil, err
	}
	found := map[string]bool{}
	for _, point := range points {
		id, ok := wanted[point.Id.GetUuid()]
		if !ok {
			return nil, errSTLPoint
		}
		if _, exists := found[id]; exists {
			return nil, errSTLPoint
		}
		enabled := point.Payload[fieldIsEnabled].GetBoolValue()
		if enabled && !allowEnabled {
			return nil, errSTLPoint
		}
		want := stlPayload(op.Chunks[id], enabled)
		if len(want) != len(point.Payload) || want[fieldContent].GetStringValue() != op.Chunks[id].Content {
			return nil, errSTLPoint
		}
		for k, v := range want {
			if !proto.Equal(v, point.Payload[k]) {
				return nil, errSTLPoint
			}
		}
		if !stlVectorOK(point.Vectors, vectors[id]) {
			return nil, errSTLPoint
		}
		found[id] = enabled
	}
	return found, nil
}

func (r *qdrantRepository) stlAppend(ctx context.Context, op *types.STLIndexCheck,
	entries []*types.IndexInfo, params map[string]any) error {
	if len(entries) == 0 || len(entries) > 32 {
		return errSTLPoint
	}
	vectors, ok := params[fieldEmbedding].(map[string][]float32)
	if !ok {
		return errSTLPoint
	}
	ids := make([]string, 0, len(entries))
	for _, entry := range entries {
		c := op.Chunks[entry.ChunkID]
		if c == nil || c.ID != entry.SourceID || c.Content != entry.Content || len(vectors[c.ID]) != 384 {
			return errSTLPoint
		}
		ids = append(ids, c.ID)
	}
	if err := r.ensureCollection(ctx, 384); err != nil {
		return err
	}
	// A prior attempt may have enabled these exact points just before
	// PostgreSQL rolled back. Replay still compares every coordinate.
	found, err := r.stlRead(ctx, op, ids, vectors, true)
	if err != nil {
		return err
	}
	add := []*q.PointStruct{}
	for _, id := range ids {
		enabled, exists := found[id]
		if op.ReadOnly && (!exists || !enabled) {
			return errSTLPoint
		}
		if !exists {
			add = append(add, &q.PointStruct{Id: q.NewID(stlPointID(id)), Vectors: q.NewVectors(vectors[id]...),
				Payload: stlPayload(op.Chunks[id], false)})
		}
	}
	if len(add) > 0 {
		if _, err = r.client.Upsert(ctx, &q.UpsertPoints{CollectionName: r.getCollectionName(384), Wait: proto.Bool(true),
			Points: add}); err != nil {
			return err
		}
		found, err = r.stlRead(ctx, op, ids, vectors, true)
		if err != nil {
			return err
		}
	}
	if len(found) != len(ids) {
		return errSTLPoint
	}
	op.Count.Add(int32(len(ids)))
	return nil
}

// The enable pass addresses only this edition in its bound collection.
func (r *qdrantRepository) stlEnable(ctx context.Context, op *types.STLIndexCheck, statuses map[string]bool) error {
	if len(statuses) == 0 || len(statuses) != len(op.Chunks) {
		return errSTLPoint
	}
	ids := make([]string, 0, len(statuses))
	for id, on := range statuses {
		if !on || op.Chunks[id] == nil || len(op.Vectors[id]) != 384 {
			return errSTLPoint
		}
		ids = append(ids, id)
	}
	slices.Sort(ids)
	exact, err := r.client.Count(ctx, &q.CountPoints{CollectionName: r.getCollectionName(384), Exact: proto.Bool(true),
		Filter: &q.Filter{Must: []*q.Condition{q.NewMatchKeywords(fieldKnowledgeBaseID, op.KBID),
			q.NewMatchKeywords(fieldKnowledgeID, op.KnowledgeID)}}})
	if err != nil || exact != uint64(len(ids)) {
		return errSTLPoint
	}
	change := []*q.PointId{}
	for batch := range slices.Chunk(ids, 64) {
		found, err := r.stlRead(ctx, op, batch, op.Vectors, true)
		if err != nil || len(found) != len(batch) {
			return errSTLPoint
		}
		for _, id := range batch {
			if !found[id] {
				change = append(change, q.NewID(stlPointID(id)))
			}
		}
	}
	if len(change) > 0 {
		if op.ReadOnly {
			return errSTLPoint
		}
		_, err := r.client.SetPayload(ctx, &q.SetPayloadPoints{CollectionName: r.getCollectionName(384),
			Wait: proto.Bool(true), Payload: newQdrantValueMap(map[string]any{fieldIsEnabled: true}),
			PointsSelector: q.NewPointsSelectorIDs(change)})
		if err != nil {
			return err
		}
	}
	for batch := range slices.Chunk(ids, 64) {
		found, err := r.stlRead(ctx, op, batch, op.Vectors, true)
		if err != nil {
			return err
		}
		for _, id := range batch {
			if !found[id] {
				return errSTLPoint
			}
		}
		op.Count.Add(int32(len(batch)))
	}
	return nil
}
