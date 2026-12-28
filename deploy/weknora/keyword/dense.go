// Optional v0.9.1 overlay. Keep the original query, threshold and ACL filter.
package qdrant

import (
	"github.com/Tencent/WeKnora/internal/types"
	q "github.com/qdrant/go-client/qdrant"
	"google.golang.org/protobuf/proto"
)

// Set at link time for the isolated Standard candidate only.
var stlDense string

func stlDenseParams(p types.RetrieveParams) *q.SearchParams {
	if stlDense != "wide" || len(p.KnowledgeBaseIDs) != 1 || p.KnowledgeBaseIDs[0] == "" ||
		len(p.KnowledgeIDs) < 1 || len(p.KnowledgeIDs) > 1024 ||
		p.TopK < 1 || p.TopK > 500 || len(p.Embedding) != 384 {
		return nil
	}
	// A wider graph search, never a second retrieval or an unbounded full scan.
	return &q.SearchParams{HnswEf: proto.Uint64(uint64(min(1024, max(128, 4*p.TopK))))}
}
