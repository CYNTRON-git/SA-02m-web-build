package main

import (
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"unsafe"
)

const target = "/dev/mmcblk2"
const sysBlock = "/sys/class/block/mmcblk2"

func openRegular(path string) (*os.File, error) {
	f, err := os.OpenFile(path, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, err
	}
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() {
		f.Close()
		return nil, fmt.Errorf("not a regular file: %s", path)
	}
	return f, nil
}

type emmc struct {
	reader *os.File // holds the exclusive block-device claim throughout preflight, write and verify
	writer *os.File
	dev    uint64
	cid    string
}

func attr(name string) (string, error) {
	data, err := os.ReadFile(filepath.Join(sysBlock, name))
	return strings.TrimSpace(string(data)), err
}

func deviceID(f *os.File) (uint64, error) {
	var st syscall.Stat_t
	if err := syscall.Fstat(int(f.Fd()), &st); err != nil {
		return 0, err
	}
	if st.Mode&syscall.S_IFMT != syscall.S_IFBLK {
		return 0, fmt.Errorf("target is not a block device")
	}
	return uint64(st.Rdev), nil
}

func validateSize(f *os.File) error {
	// BLKGETSIZE64 is _IOR(0x12, 114, size_t), returning a 64-bit value on both ABIs.
	cmd := uintptr(0x80001272) | (unsafe.Sizeof(uintptr(0)) << 16)
	var size uint64
	if _, _, errno := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), cmd, uintptr(unsafe.Pointer(&size))); errno != 0 {
		return errno
	}
	if size != uint64(imageBytes) {
		return fmt.Errorf("wrong eMMC capacity: %d", size)
	}
	return nil
}

func (d *emmc) guard() error {
	required := map[string]string{"device/type": "MMC", "removable": "0", "ro": "0", "size": strconv.FormatInt(imageBytes/512, 10), "device/cid": d.cid}
	for name, want := range required {
		value, err := attr(name)
		if err != nil || value != want {
			return fmt.Errorf("unexpected target attribute: %s", name)
		}
	}
	// /dev/mmcblk2 must still refer to the very same sysfs device.
	major := (d.dev>>8)&0xfff | (d.dev>>32)&0xfffff000
	minor := d.dev&0xff | (d.dev>>12)&0xffffff00
	if v, err := attr("dev"); err != nil || v != fmt.Sprintf("%d:%d", major, minor) {
		return fmt.Errorf("eMMC device number mismatch")
	}
	if _, err := os.Stat("/sys/module/g_mass_storage"); !os.IsNotExist(err) {
		return fmt.Errorf("mass-storage export present or unknown")
	}
	return validateSize(d.reader)
}

func (d *emmc) openWrite() error {
	// A separate descriptor permits a genuine read-only preflight without dropping
	// the exclusive claim. No other filesystem can claim the eMMC in between.
	f, err := os.OpenFile(target, os.O_RDWR|syscall.O_DIRECT|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	id, err := deviceID(f)
	if err != nil || id != d.dev {
		f.Close()
		return fmt.Errorf("target changed before write")
	}
	d.writer = f
	return nil
}

func (d *emmc) ReadAt(b []byte, off int64) (int, error)  { return d.reader.ReadAt(b, off) }
func (d *emmc) WriteAt(b []byte, off int64) (int, error) { return d.writer.WriteAt(b, off) }
func (d *emmc) Sync() error                              { return d.writer.Sync() }

func run() (bool, error) {
	if len(os.Args) != 4 || os.Args[3] != target {
		return false, fmt.Errorf("usage: writer manifest payload /dev/mmcblk2")
	}
	f, err := openRegular(os.Args[1])
	if err != nil {
		return false, err
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, (2<<20)+1))
	if err != nil {
		return false, err
	}
	if len(data) > 2<<20 {
		return false, fmt.Errorf("oversized manifest")
	}
	m, err := parseMap(data, manifestSHA, imageBytes, imageSHA)
	if err != nil {
		return false, err
	}
	payload, err := openRegular(os.Args[2])
	if err != nil {
		return false, err
	}
	defer payload.Close()
	info, err := payload.Stat()
	if err != nil {
		return false, err
	}
	if info.Size() != m.payloadBytes {
		return false, fmt.Errorf("unexpected payload size: %d", info.Size())
	}
	rd, err := os.OpenFile(target, os.O_RDONLY|syscall.O_EXCL|syscall.O_DIRECT|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return false, err
	}
	defer rd.Close()
	id, err := deviceID(rd)
	if err != nil {
		return false, err
	}
	cid, err := attr("device/cid")
	if err != nil || len(cid) != 32 || cid != os.Getenv("SA02M_EXPECTED_CID") {
		return false, fmt.Errorf("eMMC identity missing or changed since launcher preflight")
	}
	d := &emmc{reader: rd, dev: id, cid: cid}
	if err := d.guard(); err != nil {
		return false, err
	}
	changed, err := transfer(m, payload, d, d.guard, d.openWrite, logger(os.Stdout))
	if d.writer != nil {
		closeErr := d.writer.Close()
		if err == nil {
			err = closeErr
		}
	}
	return changed, err
}

func main() {
	changed, err := run()
	if err == nil {
		return
	}
	if changed {
		fmt.Fprintf(os.Stderr, "FAILED_AFTER_WRITE: %v\n", err)
		os.Stderr.Sync()
		os.Exit(1)
	}
	fmt.Fprintf(os.Stderr, "REFUSED_NO_WRITES: %v\n", err)
	os.Stderr.Sync()
	os.Exit(2)
}
