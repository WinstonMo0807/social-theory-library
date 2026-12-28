package service

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"github.com/Tencent/WeKnora/internal/types"
	"testing"
)

func TestSTLEditionSeal(t *testing.T) {
	var s stlSeal
	s.Binding.KB = "public-pilot"
	s.Count = 1
	s.Document = "edition"
	src := types.STLEdition{Document: "edition", Access: "public", Count: 1}
	request := types.STLRequest{Source: src, Title: "title", Entries: []types.STLEntry{{}}, Vectors: [][]float32{make([]float32, 384)}}
	final := types.STLRequest{Source: src, Title: "title", Commit: true}
	body := func(v types.STLRequest) []byte {
		raw, err := json.Marshal(v)
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	seal := func(raw []byte) string {
		sum := sha256.Sum256(raw)
		return hex.EncodeToString(sum[:])
	}
	raw, commit := body(request), body(final)
	s.Hashes = []string{seal(raw), seal(commit)}
	if _, pos, ok := s.decode(s.Binding.KB, raw); !ok || pos != 0 {
		t.Fatal("data")
	}
	if _, pos, ok := s.decode(s.Binding.KB, commit); !ok || pos != 1 {
		t.Fatal("commit")
	}
	if _, _, ok := s.decode("other", raw); ok {
		t.Fatal("cross KB")
	}
	request.Vectors[0][0] = 1
	if _, _, ok := s.decode(s.Binding.KB, body(request)); ok {
		t.Fatal("changed vector")
	}
	request.Source.Access = "private"
	s.Hashes[0] = seal(body(request))
	if _, _, ok := s.decode(s.Binding.KB, body(request)); ok {
		t.Fatal("nonpublic")
	}
	request.Source = src
	request.Entries[0].Position.Ordinal = 1
	s.Hashes[0] = seal(body(request))
	if _, _, ok := s.decode(s.Binding.KB, body(request)); ok {
		t.Fatal("shifted entry")
	}
}

func TestSTLEditionAccessClasses(t *testing.T) {
	if _, ok := stlApprovals(); !ok {
		t.Fatal("invalid private receipt")
	}
	type batch struct{ Documents []*stlSeal }
	var env batch
	for i := 0; i < 57; i++ {
		s := &stlSeal{Document: fmt.Sprintf("%064x", i+1), Access: "registered", Count: 2273}
		if i < 10 {
			s.Access = "public"
			s.Count = 4308
		}
		if i == 56 {
			s.Count = 106854 - 46*2273
		}
		s.Binding.Name = "books"
		s.Binding.Embedding = "e5"
		s.Binding.KB = "kb-" + s.Access
		for j := 0; j < (s.Count+31)/32+1; j++ {
			s.Hashes = append(s.Hashes, fmt.Sprintf("%064x", i*1000+j))
		}
		env.Documents = append(env.Documents, s)
	}
	validate := func(want bool) {
		raw, err := json.Marshal(env)
		if err != nil {
			t.Fatal(err)
		}
		if _, ok := stlCheckApprovals(raw); ok != want {
			t.Fatal("invalid acceptance", want)
		}
	}
	validate(true)
	original := env.Documents[10].Binding.KB
	env.Documents[10].Binding.KB = env.Documents[0].Binding.KB
	validate(false)
	env.Documents[10].Binding.KB = original
	env.Documents[10].Access = "private"
	validate(false)
	env.Documents[10].Access = "registered"
	env.Documents[10].Hashes[0] = env.Documents[0].Hashes[0]
	validate(false)
}

func TestSTLEditionReadback(t *testing.T) {
	c := types.Chunk{ID: "id", Content: " 甲 ", SourceContent: " 甲 ", IndexStatus: "processing", Metadata: types.JSON("{}")}
	for i, f := range []func(*types.Chunk){
		func(v *types.Chunk) { v.Content = "甲" },
		func(v *types.Chunk) { v.SourceContent = "甲" },
		func(v *types.Chunk) { v.ContentRevision++ },
		func(v *types.Chunk) { v.IndexStatus = "failed" },
		func(v *types.Chunk) { v.KnowledgeBaseID = "other" },
		func(v *types.Chunk) { v.IsEnabled = true },
		func(v *types.Chunk) { v.PreChunkID = "other" },
		func(v *types.Chunk) { v.StartAt++ },
		func(v *types.Chunk) { v.Metadata = types.JSON("{\"Source\":{\"Revision\":\"later\"}}") },
		func(v *types.Chunk) { v.SourceLocators = types.SourceLocators{{Page: 1}} },
	} {
		actual := c
		if !stlEqual(&actual, &c, false) || stlEqual(&actual, &c, true) {
			t.Fatal("state")
		}
		f(&actual)
		if stlEqual(&actual, &c, false) {
			t.Fatal(i)
		}
	}
}
