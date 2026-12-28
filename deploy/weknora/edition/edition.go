// Optional pre-segmented input adapter. Build via overlay against WeKnora v0.9.1.
// The caller must authenticate, bind the target KB and recheck the signed-in
// STL reader's scope before resolving a batch. This is not an HTTP endpoint.
package types

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/google/uuid"
)

// Projection identity and evidence identity have separate lifetimes.
type STLEdition struct {
	Document, Work, Edition, Asset, Revision, Publication, Access, FileHash, TextHash, Model string
	Count                                                                                    int
}
type STLSegment struct {
	Page                    int
	Label, PageID, PageHash string
	Start, End              int
	Checksum                string
}
type STLWindow struct {
	Window, Anchor, Checksum, InputHash string
	Ordinal, Offset                     int
	Segments                            []STLSegment
}
type STLEntry struct {
	Position       STLWindow
	Fragments      []string
	Previous, Next string
}
type STLMetadata struct {
	Source   STLEdition
	Evidence STLWindow
}

func stlHash(s string) string {
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])
}

func validSTLHash(s string) bool {
	b, err := hex.DecodeString(s)
	return err == nil && len(b) == 32
}

var errSTLWindow = errors.New("invalid STL source or window")

func stlID(parent uuid.UUID, value string) string {
	if value == "" {
		return ""
	}
	return uuid.NewSHA1(parent, []byte("window/"+value)).String()
}

// STLBuildChunk never infers a speaker or assigns readiness. Offset is in
// Unicode codepoints of the corrected revision with LF between physical pages.
// The page ranges of a discontinuous quote, not this technical offset, are
// authoritative. Such a quote is supplied as separate evidence fragments.
func STLBuildChunk(k *Knowledge, src STLEdition, e STLEntry) (*Chunk, error) {
	if k == nil || k.TenantID == 0 || k.KnowledgeBaseID == "" || k.FileHash != src.FileHash ||
		!validSTLHash(src.FileHash) || !validSTLHash(src.TextHash) || !validSTLHash(src.Document) ||
		src.Work == "" || src.Edition == "" || src.Asset == "" || src.Revision == "" || src.Publication == "" ||
		src.Model == "" || src.Access == "" {
		return nil, errSTLWindow
	}
	parent, err := uuid.Parse(k.ID)
	if err != nil || parent == uuid.Nil {
		return nil, errSTLWindow
	}
	p := e.Position
	if p.Window == "" || p.Anchor == "" || !validSTLHash(p.InputHash) || p.Ordinal < 0 || p.Ordinal >= src.Count ||
		(e.Previous == "") != (p.Ordinal == 0) || (e.Next == "") != (p.Ordinal == src.Count-1) ||
		p.Window == e.Previous || p.Window == e.Next || (e.Previous != "" && e.Previous == e.Next) ||
		len(p.Segments) == 0 || len(p.Segments) > 100 || len(p.Segments) != len(e.Fragments) {
		return nil, errSTLWindow
	}
	locs := make(SourceLocators, 0, len(p.Segments))
	for i, seg := range p.Segments {
		s := e.Fragments[i]
		if seg.Page < 1 || seg.Start < 0 || seg.End <= seg.Start || seg.PageID == "" ||
			!validSTLHash(seg.PageHash) || !utf8.ValidString(s) || strings.IndexByte(s, 0) >= 0 ||
			utf8.RuneCountInString(s) != seg.End-seg.Start || stlHash(s) != seg.Checksum ||
			(i > 0 && (seg.Page < p.Segments[i-1].Page || (seg.Page == p.Segments[i-1].Page &&
				(seg.Start < p.Segments[i-1].End || seg.PageID != p.Segments[i-1].PageID ||
					seg.PageHash != p.Segments[i-1].PageHash)))) {
			return nil, errSTLWindow
		}
		locs = append(locs, SourceLocator{Type: SourceLocatorPDF, Mapping: "exact", Page: seg.Page,
			SourceID: p.Anchor, SourceHash: k.FileHash, Quote: s})
	}
	content := strings.Join(e.Fragments, "\n")
	if stlHash(content) != p.Checksum || p.Offset < p.Segments[0].Start {
		return nil, errSTLWindow
	}
	end := p.Offset + utf8.RuneCountInString(content)
	if end <= p.Offset {
		return nil, errSTLWindow
	}
	meta, err := json.Marshal(STLMetadata{Source: src, Evidence: p})
	if err != nil {
		return nil, err
	}
	return &Chunk{ID: stlID(parent, p.Window), TenantID: k.TenantID, KnowledgeBaseID: k.KnowledgeBaseID, KnowledgeID: k.ID,
		ChunkIndex: p.Ordinal, ChunkType: ChunkTypeText, Content: content, SourceContent: content, ContentHash: p.Checksum,
		StartAt: p.Offset, EndAt: end, IsEnabled: false, IndexStatus: "processing", SourceLocators: locs,
		PreChunkID: stlID(parent, e.Previous), NextChunkID: stlID(parent, e.Next), Metadata: meta}, nil
}
