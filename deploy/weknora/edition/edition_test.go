package types

import (
	"encoding/json"
	"fmt"
	"os"
	"reflect"
	"strings"
	"testing"
	"unicode/utf8"

	"github.com/google/uuid"
)

func testSTLBinding(src STLEdition) *Knowledge {
	// A deterministic in-memory test fixture only. No workspace or account is created.
	return &Knowledge{ID: uuid.NewSHA1(uuid.NameSpaceURL, []byte(src.Document)).String(),
		KnowledgeBaseID: "offline-only", TenantID: 1, FileHash: src.FileHash}
}

func stlRoundTrip(src STLEdition, e STLEntry) (*Chunk, error) {
	k := testSTLBinding(src)
	c, err := STLBuildChunk(k, src, e)
	if err != nil {
		return nil, err
	}
	encoded, err := c.SourceLocators.Value()
	if err != nil {
		return nil, err
	}
	var locs SourceLocators
	if err := locs.Scan(encoded); err != nil || !reflect.DeepEqual(locs, c.SourceLocators) {
		return nil, errSTLWindow
	}
	raw, err := c.Metadata.Value()
	if err != nil {
		return nil, err
	}
	var meta JSON
	if err := meta.Scan(raw); err != nil {
		return nil, err
	}
	var parsed STLMetadata
	if err := json.Unmarshal(meta, &parsed); err != nil || !reflect.DeepEqual(parsed, STLMetadata{src, e.Position}) {
		return nil, errSTLWindow
	}
	encodedChunk, err := json.Marshal(c)
	if err != nil {
		return nil, err
	}
	var decoded Chunk
	if err := json.Unmarshal(encodedChunk, &decoded); err != nil {
		return nil, err
	}
	if decoded.Content != strings.Join(e.Fragments, "\n") || c.SourceContent != decoded.Content ||
		decoded.IndexStatus != "processing" || decoded.IsEnabled || decoded.KnowledgeID != k.ID ||
		!reflect.DeepEqual(decoded.SourceLocators, locs) || decoded.ID != c.ID {
		return nil, errSTLWindow
	}
	for i, loc := range locs {
		if loc.Quote != e.Fragments[i] || loc.Page != e.Position.Segments[i].Page || loc.SourceHash != src.FileHash ||
			loc.SourceID != e.Position.Anchor || loc.Type != "pdf" || loc.Mapping != "exact" || loc.Partial {
			return nil, errSTLWindow
		}
	}
	return c, nil
}

func TestSTLPageBoundaries(t *testing.T) {
	s := stlHash("source")
	src := STLEdition{s, "work", "edition", "asset", "revision", "publication", "scope", s, s, "model", 1}
	text := []string{" 甲🌿", "乙。 "}
	segs := []STLSegment{{1, "i", "p1", s, 2, 5, stlHash(text[0])}, {2, "二", "p2", s, 0, 3, stlHash(text[1])}}
	e := STLEntry{STLWindow{"w", "a", stlHash(strings.Join(text, "\n")), s, 0, 2, segs}, text, "", ""}
	first, err := stlRoundTrip(src, e)
	if err != nil || first.EndAt != 9 || first.EmbeddingContent() == first.Content {
		t.Fatal("runes")
	}
	same, err := stlRoundTrip(src, e)
	if err != nil || first.ID != same.ID {
		t.Fatal("unstable")
	}
	src.Count = 2
	if _, err = stlRoundTrip(src, e); err == nil {
		t.Fatal("missing neighbor")
	}
	src.Count = 1
	e.Position.Segments[0].End++
	if _, err = stlRoundTrip(src, e); err == nil {
		t.Fatal("incorrect offset")
	}
	e.Position.Segments[0].End--
	e.Fragments[0] = " 乙🌿"
	if _, err = stlRoundTrip(src, e); err == nil {
		t.Fatal("changed body")
	}
}

func TestSTLStream(t *testing.T) {
	if os.Getenv("STL_BUNDLE_MODE") != "local-pipe" {
		t.Skip()
	}
	in := json.NewDecoder(os.Stdin)
	in.DisallowUnknownFields()
	out := json.NewEncoder(os.Stdout)
	for {
		var request struct {
			Source  STLEdition
			Entries []STLEntry
			Finish  bool
		}
		if err := in.Decode(&request); err != nil {
			t.Fatal("invalid input")
		}
		if request.Finish {
			return
		}
		if len(request.Entries) < 1 || len(request.Entries) > 128 {
			t.Fatal("size")
		}
		reply := make([][]any, 0, len(request.Entries))
		for _, e := range request.Entries {
			c, err := stlRoundTrip(request.Source, e)
			if err != nil {
				t.Fatal("failed round trip")
			}
			reply = append(reply, []any{c.ID, c.KnowledgeID, c.PreChunkID, c.NextChunkID, c.ChunkIndex, c.StartAt, c.EndAt,
				stlHash(c.Content), c.EmbeddingContent() != c.Content, utf8.RuneCountInString(c.Content)})
		}
		fmt.Print("STL-RESULT ")
		if err := out.Encode(reply); err != nil {
			t.Fatal("result")
		}
	}
}
