// The signed-off chunk map represents every byte, including the omitted zero runs.
package main

import (
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"sync"
	"time"
	"unsafe"
)

const (
	imageBytes int64 = 7818182656
	imageSHA         = "c14f0b2cdf28c68ef7e7e83e00f8bdb7e1905cdb5cbc1c36625ac7893e9e787b"
	chunkBytes       = 2 << 20
)

var manifestSHA string // injected at build time; an empty pin is invalid.

type chunk struct {
	Kind              string `json:"kind"`
	Size              int    `json:"size"`
	Packed            string `json:"packed"`
	Raw               string `json:"raw"`
	packedSum, rawSum [sha256.Size]byte
}
type imageMap struct {
	Format       int     `json:"format"`
	Bytes        int64   `json:"bytes"`
	Image        string  `json:"image"`
	ChunkBytes   int     `json:"chunk_bytes"`
	Chunks       []chunk `json:"chunks"`
	payloadBytes int64
}

func parseHash(s string) (out [32]byte, err error) {
	if len(s) != 64 {
		return out, fmt.Errorf("invalid SHA-256 length")
	}
	_, err = hex.Decode(out[:], []byte(s))
	return out, err
}

func parseMap(data []byte, expectedManifest string, size int64, rawSHA string) (*imageMap, error) {
	pin, err := parseHash(expectedManifest)
	if err != nil || sha256.Sum256(data) != pin {
		return nil, fmt.Errorf("manifest SHA-256 mismatch")
	}
	var m imageMap
	if err := json.Unmarshal(data, &m); err != nil {
		return nil, err
	}
	if m.Format != 1 || m.Image != rawSHA || m.Bytes != size || m.ChunkBytes != chunkBytes ||
		m.Bytes <= 0 || m.Bytes%512 != 0 || int64(len(m.Chunks)) != (size+chunkBytes-1)/chunkBytes {
		return nil, fmt.Errorf("image identity or geometry mismatch")
	}
	for i := range m.Chunks {
		c := &m.Chunks[i]
		switch c.Kind {
		case "zero":
			if c.Size != 0 || c.Packed != "" || c.Raw != "" {
				return nil, fmt.Errorf("invalid zero chunk %d", i)
			}
			continue
		case "raw":
			if c.Size != m.sizeAt(i) || c.Raw != c.Packed {
				return nil, fmt.Errorf("invalid raw chunk %d", i)
			}
		case "zlib":
			if c.Size <= 0 || c.Size >= m.sizeAt(i) {
				return nil, fmt.Errorf("invalid compressed chunk %d", i)
			}
		default:
			return nil, fmt.Errorf("unknown chunk type at %d", i)
		}
		if c.packedSum, err = parseHash(c.Packed); err != nil {
			return nil, err
		}
		if c.rawSum, err = parseHash(c.Raw); err != nil {
			return nil, err
		}
		m.payloadBytes += int64(c.Size)
	}
	return &m, nil
}
func (m *imageMap) sizeAt(i int) int {
	remaining := m.Bytes - int64(i)*chunkBytes
	if remaining < chunkBytes {
		return int(remaining)
	}
	return chunkBytes
}

// Linux O_DIRECT requires sector-aligned pointers as well as lengths and offsets.
func aligned(n int) []byte {
	b := make([]byte, n+4095)
	offset := int((-uintptr(unsafe.Pointer(&b[0]))) & 4095)
	return b[offset : offset+n]
}

type disk interface {
	io.ReaderAt
	io.WriterAt
	Sync() error
}
type notify func(phase string, done, total int64, force bool) error

func logger(out *os.File) notify {
	var mu sync.Mutex
	last := make(map[string]time.Time)
	start := time.Now()
	info, err := out.Stat()
	regular := err == nil && info.Mode().IsRegular()
	return func(phase string, done, total int64, force bool) error {
		mu.Lock()
		defer mu.Unlock()
		if !force && time.Since(last[phase]) < 5*time.Second {
			return nil
		}
		if _, err := fmt.Fprintf(out, "%s elapsed_s=%d bytes=%d/%d\n", phase, int(time.Since(start).Seconds()), done, total); err != nil {
			return err
		}
		if regular {
			if err := out.Sync(); err != nil {
				return err
			}
		}
		last[phase] = time.Now()
		return nil
	}
}

func exactRead(src io.ReaderAt, b []byte, off int64) error {
	n, err := src.ReadAt(b, off)
	if err != nil {
		return fmt.Errorf("read at %d: %w", off, err)
	}
	if n != len(b) {
		return fmt.Errorf("short read at %d: %d/%d", off, n, len(b))
	}
	return nil
}

type prefix struct {
	first int // first chunk to write; earlier chunks already match
	fill  byte
}

// A target is admissible iff it is the exact image through some offset and
// contains a single erased byte value from that offset to the end. A boundary
// can be anywhere within a sector. Do the entire check before opening a writer.
func inspectTarget(ctx context.Context, m *imageMap, src io.ReaderAt, d io.ReaderAt, log notify) (prefix, error) {
	buf := aligned(chunkBytes)
	zeros := make([]byte, chunkBytes)
	ones := bytes.Repeat([]byte{255}, chunkBytes)
	var filled []byte
	result := prefix{first: len(m.Chunks)}
	var packedOffset int64
	for i, c := range m.Chunks {
		if err := ctx.Err(); err != nil {
			return prefix{}, err
		}
		n := m.sizeAt(i)
		off := int64(i) * chunkBytes
		b := buf[:n]
		if err := exactRead(d, b, off); err != nil {
			return prefix{}, err
		}
		if filled != nil {
			if !bytes.Equal(b, filled[:n]) {
				return prefix{}, fmt.Errorf("unexpected data after erased boundary at block %d", i)
			}
		} else {
			var uniform []byte
			switch {
			case bytes.Equal(b, zeros[:n]):
				uniform = zeros
			case bytes.Equal(b, ones[:n]):
				uniform = ones
			}
			matches := false
			if c.Kind == "zero" {
				matches = uniform != nil && uniform[0] == 0
			} else {
				matches = sha256.Sum256(b) == c.rawSum
			}
			if !matches {
				result.first = i
				if uniform != nil {
					filled = uniform
				} else {
					want := zeros[:n]
					if c.Kind != "zero" {
						packed := make([]byte, c.Size)
						if err := exactRead(src, packed, packedOffset); err != nil {
							return prefix{}, err
						}
						want = make([]byte, n)
						if err := materialize(c, packed, want); err != nil {
							return prefix{}, err
						}
					}
					j := 0
					for j < n && b[j] == want[j] {
						j++
					}
					if j == n {
						return prefix{}, fmt.Errorf("inconsistent manifest digest at chunk %d", i)
					}
					switch b[j] {
					case 0:
						filled = zeros
					case 255:
						filled = ones
					default:
						return prefix{}, fmt.Errorf("foreign eMMC data at byte %d", off+int64(j))
					}
					if !bytes.Equal(b[j:], filled[:n-j]) {
						return prefix{}, fmt.Errorf("mixed eMMC data after byte %d", off+int64(j))
					}
				}
				result.fill = filled[0]
			}
		}
		packedOffset += int64(c.Size)
		done := off + int64(n)
		if err := log("CHECK_TARGET", done, m.Bytes, done == m.Bytes); err != nil {
			return prefix{}, err
		}
	}
	return result, nil
}

func checkPayload(ctx context.Context, m *imageMap, src io.ReaderAt, log notify) error {
	buf := make([]byte, chunkBytes)
	var off int64
	for i, c := range m.Chunks {
		if err := ctx.Err(); err != nil {
			return err
		}
		if c.Size == 0 {
			continue
		}
		b := buf[:c.Size]
		if err := exactRead(src, b, off); err != nil {
			return err
		}
		if sha256.Sum256(b) != c.packedSum {
			return fmt.Errorf("payload checksum mismatch in chunk %d", i)
		}
		off += int64(c.Size)
		if err := log("CHECK_PAYLOAD", off, m.payloadBytes, off == m.payloadBytes); err != nil {
			return err
		}
	}
	return nil
}

// Source checks and target reads use independent devices. Finish both before opening the write phase.
func precheck(m *imageMap, src io.ReaderAt, d io.ReaderAt, log notify) (prefix, error) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	source := make(chan error, 1)
	go func() {
		err := checkPayload(ctx, m, src, log)
		if err != nil {
			cancel()
		}
		source <- err
	}()
	result, err := inspectTarget(ctx, m, src, d, log)
	if err != nil {
		cancel()
	}
	srcErr := <-source
	if srcErr != nil && srcErr != context.Canceled {
		return prefix{}, srcErr
	}
	if err != nil {
		return prefix{}, err
	}
	return result, srcErr
}

func materialize(c chunk, packed, raw []byte) error {
	if sha256.Sum256(packed) != c.packedSum {
		return fmt.Errorf("payload changed after precheck")
	}
	if c.Kind == "raw" {
		copy(raw, packed)
		return nil
	}
	r, err := zlib.NewReader(bytes.NewReader(packed))
	if err != nil {
		return err
	}
	defer r.Close()
	if _, err := io.ReadFull(r, raw); err != nil {
		return err
	}
	// Reading through EOF checks the zlib trailer and rejects extra uncompressed bytes.
	var end [1]byte
	if n, err := r.Read(end[:]); n != 0 || err != io.EOF {
		return fmt.Errorf("wrong expanded length or checksum")
	}
	return nil
}

type blockSlot struct {
	packed []byte
	raw    []byte
	ready  chan error
}
type loadJob struct {
	index  int
	offset int64
	slot   *blockSlot
}

func loadChunk(m *imageMap, src io.ReaderAt, job loadJob) error {
	c := m.Chunks[job.index]
	if c.Kind == "zero" {
		return nil
	}
	packed := job.slot.packed[:c.Size]
	if err := exactRead(src, packed, job.offset); err != nil {
		return err
	}
	if err := materialize(c, packed, job.slot.raw[:m.sizeAt(job.index)]); err != nil {
		return fmt.Errorf("chunk %d: %w", job.index, err)
	}
	return nil
}

// Pipeline USB reads, checksum/decompression and sequential eMMC writes. Each slot
// is reused only after its write returns. At most three chunks are in flight,
// including on failure. Buffered completions let workers finish during teardown.
func writeImage(m *imageMap, src io.ReaderAt, d disk, start prefix, log notify) error {
	const window = 3
	slots := [window]blockSlot{}
	zeros := aligned(chunkBytes)
	jobs := make(chan loadJob, window)
	var workers sync.WaitGroup
	for j := range slots {
		slots[j] = blockSlot{packed: make([]byte, chunkBytes), raw: aligned(chunkBytes), ready: make(chan error, 1)}
		workers.Add(1)
		go func() {
			defer workers.Done()
			for job := range jobs {
				job.slot.ready <- loadChunk(m, src, job)
			}
		}()
	}
	defer func() { close(jobs); workers.Wait() }()
	var pos int64
	for _, c := range m.Chunks[:start.first] {
		pos += int64(c.Size)
	}
	schedule := func(i int) {
		if i < len(m.Chunks) {
			jobs <- loadJob{index: i, offset: pos, slot: &slots[i%window]}
			pos += int64(m.Chunks[i].Size)
		}
	}
	for i := start.first; i < start.first+window; i++ {
		schedule(i)
	}
	for i := start.first; i < len(m.Chunks); i++ {
		slot := &slots[i%window]
		if err := <-slot.ready; err != nil {
			return err
		}
		c := m.Chunks[i]
		n := m.sizeAt(i)
		off := int64(i) * chunkBytes
		if c.Kind != "zero" || start.fill != 0 {
			data := slot.raw[:n]
			if c.Kind == "zero" {
				data = zeros[:n]
			}
			written, err := d.WriteAt(data, off)
			if err != nil {
				return fmt.Errorf("write at %d: %w", off, err)
			}
			if written != n {
				return fmt.Errorf("short write at %d", off)
			}
		}
		schedule(i + window)
		done := off + int64(n)
		if err := log("WRITE", done, m.Bytes, done == m.Bytes); err != nil {
			return err
		}
	}
	return d.Sync()
}

// Read sequentially with direct I/O. Hash data chunks on separate cores while the next block is in flight.
// The bounded buffer pool keeps memory use independent of flash capacity.
func verify(m *imageMap, d io.ReaderAt, log notify) error {
	type job struct {
		i int
		b []byte
	}
	const workers = 2
	buffers := make(chan []byte, workers+1)
	for i := 0; i < cap(buffers); i++ {
		buffers <- aligned(chunkBytes)
	}
	jobs := make(chan job, workers)
	failures := make(chan error, 1)
	var wg sync.WaitGroup
	zeros := make([]byte, chunkBytes)
	for w := 0; w < workers; w++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := range jobs {
				c := m.Chunks[j.i]
				ok := false
				if c.Kind == "zero" {
					ok = bytes.Equal(j.b, zeros[:len(j.b)])
				} else {
					ok = sha256.Sum256(j.b) == c.rawSum
				}
				if !ok {
					select {
					case failures <- fmt.Errorf("eMMC readback mismatch at %d", int64(j.i)*chunkBytes):
					default:
					}
				}
				buffers <- j.b[:chunkBytes]
			}
		}()
	}
	var readErr error
	for i := range m.Chunks {
		select {
		case readErr = <-failures:
		default:
		}
		if readErr != nil {
			break
		}
		b := (<-buffers)[:m.sizeAt(i)]
		off := int64(i) * chunkBytes
		if readErr = exactRead(d, b, off); readErr != nil {
			break
		}
		jobs <- job{i, b}
		if readErr = log("READBACK", off+int64(len(b)), m.Bytes, false); readErr != nil {
			break
		}
	}
	close(jobs)
	wg.Wait()
	if readErr != nil {
		return readErr
	}
	select {
	case err := <-failures:
		return err
	default:
		return log("READBACK", m.Bytes, m.Bytes, true)
	}
}

func transfer(m *imageMap, src io.ReaderAt, d disk, guard func() error, openWrite func() error, log notify) (bool, error) {
	if err := log("PRECHECK", 0, m.Bytes, true); err != nil {
		return false, err
	}
	start, err := precheck(m, src, d, log)
	if err != nil {
		return false, err
	}
	if err := guard(); err != nil {
		return false, err
	}
	if start.first == len(m.Chunks) {
		if err := log("ALREADY_EXACT", m.Bytes, m.Bytes, true); err != nil {
			return false, err
		}
		return false, log("DATA_VERIFIED", m.Bytes, m.Bytes, true)
	}
	if err := openWrite(); err != nil {
		return false, err
	}
	if err := log("WRITE_STARTED", int64(start.first)*chunkBytes, m.Bytes, true); err != nil {
		return false, err
	}
	if err := writeImage(m, src, d, start, log); err != nil {
		return true, err
	}
	if err := log("READBACK", 0, m.Bytes, true); err != nil {
		return true, err
	}
	if err := verify(m, d, log); err != nil {
		return true, err
	}
	return true, log("DATA_VERIFIED", m.Bytes, m.Bytes, true)
}
