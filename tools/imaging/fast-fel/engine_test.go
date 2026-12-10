package main

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"testing"
)

type testDisk struct {
	b           []byte
	writes      int
	firstOffset int64
	corruptAt   int
	shortRead   bool
}

func (d *testDisk) ReadAt(buf []byte, off int64) (int, error) {
	n := copy(buf, d.b[off:])
	if d.shortRead && n > 0 {
		return n - 1, nil
	}
	return n, nil
}
func (d *testDisk) WriteAt(buf []byte, off int64) (int, error) {
	if d.writes == 0 {
		d.firstOffset = off
	}
	d.writes++
	return copy(d.b[off:], buf), nil
}
func (d *testDisk) Sync() error {
	if d.corruptAt >= 0 {
		d.b[d.corruptAt] ^= 1
	}
	return nil
}
func checksum(b []byte) string { return fmt.Sprintf("%x", sha256.Sum256(b)) }

type fixture struct {
	m                      *imageMap
	manifest, payload, raw []byte
}

func makeFixture(t *testing.T) fixture {
	t.Helper()
	// Force both codecs plus two omitted extents; the last raw block is partial.
	a := bytes.Repeat([]byte{91, 73, 155, 234}, chunkBytes/4)
	last := bytes.Repeat([]byte{67}, 1024)
	zero := make([]byte, chunkBytes)
	var compressed bytes.Buffer
	z := zlib.NewWriter(&compressed)
	if _, err := z.Write(a); err != nil {
		t.Fatal(err)
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	raw := bytes.Join([][]byte{a, zero, a, zero, last}, nil)
	pack := bytes.Join([][]byte{compressed.Bytes(), a, last}, nil)
	chunks := []chunk{
		{Kind: "zlib", Size: compressed.Len(), Packed: checksum(compressed.Bytes()), Raw: checksum(a)},
		{Kind: "zero"},
		{Kind: "raw", Size: len(a), Packed: checksum(a), Raw: checksum(a)},
		{Kind: "zero"},
		{Kind: "raw", Size: len(last), Packed: checksum(last), Raw: checksum(last)},
	}
	doc := imageMap{Format: 1, Bytes: int64(len(raw)), Image: checksum(raw), ChunkBytes: chunkBytes, Chunks: chunks}
	manifest, err := json.Marshal(doc)
	if err != nil {
		t.Fatal(err)
	}
	m, err := parseMap(manifest, checksum(manifest), int64(len(raw)), checksum(raw))
	if err != nil {
		t.Fatal(err)
	}
	return fixture{m, manifest, pack, raw}
}
func quiet(string, int64, int64, bool) error { return nil }

func TestMatchingPrefixAndUniformTail(t *testing.T) {
	f := makeFixture(t)
	for _, tc := range []struct {
		cut  int
		fill byte
	}{
		{0, 0}, {0, 255}, {1, 0}, {301, 255}, {chunkBytes, 0}, {chunkBytes + 99, 255}, {2*chunkBytes + 11, 0}, {len(f.raw) - 1, 255}, {len(f.raw), 0},
	} {
		t.Run(fmt.Sprintf("cut%d-fill%d", tc.cut, tc.fill), func(t *testing.T) {
			b := bytes.Repeat([]byte{tc.fill}, len(f.raw))
			copy(b[:tc.cut], f.raw[:tc.cut])
			d := &testDisk{b: b, corruptAt: -1}
			opened := false
			changed, err := transfer(f.m, bytes.NewReader(f.payload), d, func() error { return nil }, func() error { opened = true; return nil }, quiet)
			if err != nil || !bytes.Equal(d.b, f.raw) {
				t.Fatalf("wrong result: %v", err)
			}
			if want := tc.cut != len(f.raw); changed != want || opened != want || (d.writes != 0) != want {
				t.Fatalf("changed=%v opened=%v writes=%d", changed, opened, d.writes)
			}
			if d.writes != 0 && d.firstOffset < int64(tc.cut/chunkBytes*chunkBytes) {
				t.Fatalf("rewrote verified prefix: %v", d.firstOffset)
			}
		})
	}
}

func TestRefuseWithoutWrite(t *testing.T) {
	f := makeFixture(t)
	for _, which := range []string{"mixed-tail", "foreign-first", "wrong-prefix", "island", "short-target", "damaged-source", "guard", "open", "log"} {
		t.Run(which, func(t *testing.T) {
			d := &testDisk{b: make([]byte, len(f.raw)), corruptAt: -1}
			payload := bytes.Clone(f.payload)
			guard := func() error { return nil }
			opened := false
			open := func() error { opened = true; return nil }
			log := quiet
			switch which {
			case "mixed-tail":
				d.b[len(d.b)-1] = 255
			case "foreign-first":
				d.b[0] = 123
			case "wrong-prefix":
				copy(d.b[:4111], f.raw[:4111])
				d.b[511] = 17
			case "island":
				copy(d.b[:4111], f.raw[:4111])
				copy(d.b[3*chunkBytes:], f.raw[2*chunkBytes:2*chunkBytes+222])
			case "short-target":
				d.shortRead = true
			case "damaged-source":
				payload[len(payload)-1] ^= 1
			case "guard":
				guard = func() error { return errors.New("guard") }
			case "open":
				open = func() error { return errors.New("open") }
			case "log":
				log = func(string, int64, int64, bool) error { return errors.New("log") }
			}
			changed, err := transfer(f.m, bytes.NewReader(payload), d, guard, open, log)
			if err == nil || changed || opened || d.writes != 0 {
				t.Fatalf("did not refuse safely: changed %v opened %v writes %d err %v", changed, opened, d.writes, err)
			}
		})
	}
}

func TestReadbackAlsoChecksSkippedAndPreviouslyCorrectBytes(t *testing.T) {
	f := makeFixture(t)
	for _, badAt := range []int{0, chunkBytes + 15, len(f.raw) - 1} {
		b := make([]byte, len(f.raw))
		copy(b[:2*chunkBytes], f.raw[:2*chunkBytes])
		d := &testDisk{b: b, corruptAt: badAt}
		changed, err := transfer(f.m, bytes.NewReader(f.payload), d, func() error { return nil }, func() error { return nil }, quiet)
		if !changed || err == nil {
			t.Fatalf("missed post-write corruption at byte %d", badAt)
		}
	}
}

func TestPinsAndBounds(t *testing.T) {
	f := makeFixture(t)
	for _, tc := range []struct {
		pin  string
		size int64
		raw  string
	}{
		{"", f.m.Bytes, f.m.Image}, {checksum([]byte("wrong")), f.m.Bytes, f.m.Image}, {checksum(f.manifest), f.m.Bytes - 512, f.m.Image}, {checksum(f.manifest), f.m.Bytes, checksum([]byte("wrong"))},
	} {
		if _, err := parseMap(f.manifest, tc.pin, tc.size, tc.raw); err == nil {
			t.Fatal("wrong pin or identity accepted")
		}
	}
}

// A USB read error or changed payload after the successful preflight must not
// produce a verified result, even when other decode jobs have already finished.
func TestPipelineErrorsCannotReportSuccess(t *testing.T) {
	f := makeFixture(t)
	for _, tc := range []string{"modified-source", "write-log", "readback-log"} {
		t.Run(tc, func(t *testing.T) {
			d := &testDisk{b: make([]byte, len(f.raw)), corruptAt: -1}
			payload := bytes.Clone(f.payload)
			guard := func() error {
				if tc == "modified-source" {
					payload[len(payload)-1] ^= 255
				}
				return nil
			}
			verified := false
			log := func(phase string, _ int64, _ int64, _ bool) error {
				if (tc == "write-log" && phase == "WRITE") || (tc == "readback-log" && phase == "READBACK") {
					return errors.New("removed log media")
				}
				if phase == "DATA_VERIFIED" {
					verified = true
				}
				return nil
			}
			changed, err := transfer(f.m, bytes.NewReader(payload), d, guard, func() error { return nil }, log)
			if err == nil || !changed || verified {
				t.Fatalf("err %v changed %v verified %v", err, changed, verified)
			}
		})
	}
}
