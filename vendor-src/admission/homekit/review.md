# Optional HomeKit OpenSSL review, 4 December 2026

The exact ARMv7 wheel for cryptography 51.0.1 contains OpenSSL 4.1.1. The
source freeze covers the optional bridge, adjacent imports, unit and install
recipes. The wheel manifest includes the two CPython 3.12 distributions.
The release gate verifies the actual ARM wheel directory and the donor's
fresh absence receipt. Installed optional bridges also require native origin
and distribution evidence in the device inventory.

The 114-file product manifest includes the bridge API and installer, the Alice
connection and its new TLS socket wrapper. The wrapper imports Python's standard
library and retains the peer and hostname checks of its system SSL context.
The admission review also hashes the panel entry points, fixed privilege grants,
service helpers, recovery unit and shared worker. Its configuration subprocess
uses the web account and the bridge's existing config parser. The separate
Home Connect branch of the worker imports its own config parser and file helpers.
The wheelhouse, Python distributions, bundled provider and two SBOMs are unchanged.

Source compatibility addendum, 13 December 2026. The candidate changes
seven files relative to the 4 December inventory. The scan now identifies mixed
WB and MR modules and imports the standard signal module. Telemetry delays
retries on an occupied bus. Carel adds a read-only operating state and counts
complete polls. Non-finite Carel data marks a failed sensor through the
standard Python math module. DTV and CE mark failed readings. The HomeKit engine signals
an unavailable sensor when all of its mapped readings are missing. Buttons
and command targets keep their existing semantics. The engine and registry
tests include lost readings, recovery and zero values. The client reloads
the device catalogue before a new Socket.IO peer can request it, then
checks for edits made during the handshake. The HomeKit installation
steps and native dependencies are unchanged. The earlier artifact review below remains historical.
ARMv7 installation, physical pairing and current release admission for this
candidate have not been established by this source check.

Follow-up for the same TEST application. Eight additional inputs changed
from the 93a44002 tree. The event bridge rechecks CE firmware after a
line interruption, invalidates pending replies on a new lease and filters
unconfirmed measurements. The Alice client,
Socket.IO adapter, binding helpers and configuration API handle interrupted
unlink, stale enrollment responses and incomplete issue results. Readers
and writers share a lock during publication of a replacement enrollment.
The config service publishes its local socket after listen succeeds. The
HomeKit engine, Python dependencies, wheel hashes and installation recipe
are unchanged by this follow-up. This inventory only binds the changed
sources. Release admission still requires the target evidence.

The bench naming correction following the ab2e81cf package changes
two more source hashes. Only the AHU PLC descriptions in the TCP
client comment and the probe module docstring changed. The handshake,
register map, runtime dependencies and HomeKit code are unchanged.

Installer addendum, 13 December 2026. The shared library gains one
logrotate helper called by the system, flasher and agent installation steps.
It is not called by the HomeKit, Alice or rules install steps. No interpreter,
wheel or HomeKit service path changed. The installation profile digest below
includes this change.

The complete upstream archive contains 313 CNA records. Upstream npm semver
evaluated all 411 supported ranges. The previous 4.0.3 version matched 16
advisories. Version 4.1.1 matched zero. The independent historical review
covers exactly 445 additional rows, including 443 bounded to 0.x or 1.x,
the historical FIPS module and an explicitly unaffected singleton. Comparison
uses the full canonical row hashes and the current upstream tree. No advisory
receives a VEX exemption for this candidate. OSV checks for Rust, cffi and
Python dependencies run in their respective admission scopes.

[OpenSSL source archive](https://github.com/openssl/release-metadata/tree/a96fff9d2ca0c010191bd94e075ce2bef05064b9/secjson)

```json
{
  "artifact": {
    "elf": "cryptography/hazmat/bindings/_rust.abi3.so",
    "elf_sha256": "0d1dbf7f70a7cb522afb20e617b1ef59a63980ba0b741819d06ad25fd024e588",
    "pyca_workspace_crates": [
      {
        "name": "cryptography-cffi",
        "parent": "cryptography",
        "version": "0.51.1"
      },
      {
        "name": "cryptography-crypto",
        "parent": "cryptography",
        "version": "0.51.1"
      },
      {
        "name": "cryptography-keepalive",
        "parent": "cryptography",
        "version": "0.51.1"
      },
      {
        "name": "cryptography-key-parsing",
        "parent": "cryptography",
        "version": "0.51.1"
      },
      {
        "name": "cryptography-openssl",
        "parent": "cryptography",
        "version": "0.51.1"
      },
      {
        "name": "cryptography-x509",
        "parent": "cryptography",
        "version": "0.51.1"
      },
      {
        "name": "cryptography-x509-verification",
        "parent": "cryptography",
        "version": "0.51.1"
      }
    ],
    "sboms": {
      "cryptography-51.0.1.dist-info/sboms/cryptography-rust.cyclonedx.json": "5be90a0a0ca558e7662da0805d7534df4f7356d14b61c1a528357acfa0fc1953",
      "cryptography-51.0.1.dist-info/sboms/sbom.json": "eac86c483502629d248a96e0f27f8f769542854b83ced8af3793dcc31c26f64d"
    },
    "version": "4.1.1",
    "wheel": "cryptography-51.0.1-cp311-abi3-manylinux_2_31_armv7l.whl",
    "wheel_sha256": "fe98363c62de07fa9ac1644432df4981eeefede15d14284b75dd365493b0a4dd"
  },
  "assessment": "OpenSSL upstream range evaluation, independently repeated on 2026-12-04",
  "builder_inputs_sha256": "5be2d81ffea9a9b6a0fc908bd047cbea6b6e7dd1c1536f53772dae4513161b0d",
  "extra_source_files": {
    "etc/sa02m-homekit/sa02m-homekit.conf": "7ef6ec23074899765c6e9aed2266b87d1d8ad38f7b4782857efe926cd61ba5f2",
    "etc/sudoers.d/sa02m-homeconnect": "d36e8d94a2b1d028592609725679dd248ec91c07c7e6d040249dc52decc0d85f",
    "etc/sudoers.d/sa02m-homekit": "e0a1ea682605bb43c11164dc351e66b2575f97950ca1ff0b4c2efb6c9e589186",
    "etc/systemd/system/sa02m-optional-transition-recover@.service": "580b1d27bee81534001348adf5004d6a94ed37a83270b870c087753d3e00a8fb",
    "install.sh": "cad02d1761a4a5b03b522ead358f6a52d6d0d95b9bc2309baaf64937d9eb09e4",
    "opt/sa02m-homeconnect/sa02m_homeconnect/__init__.py": "67913b1c974ca570f01ac759e5a4d873c9398519ad66ba020d0abc7c6e26c87c",
    "opt/sa02m-homeconnect/sa02m_homeconnect/config.py": "57926ffdd51d723e02de49294785e4666114cea80e7fafe64720aa4ab0fc0bd4",
    "opt/sa02m-homeconnect/sa02m_homeconnect/constants.py": "a49c91388a8284d0645e19baae6fe26117b1f156e671e02e6ed380e8b4b382a2",
    "opt/sa02m-homeconnect/sa02m_homeconnect/fsutil.py": "b1354041e8257b7c32304c88695c2c9f3e035b1fabf998bb35fc9ec46335745e",
    "opt/sa02m-python-manager/runtime.json": "8ad85d03c88ed132522553419af522460a16ae8d931260cd08a7b9f5ba1dfd6d",
    "scripts/06d-homeconnect.sh": "da9ddaadd8769c46d612cadff1073578907e79cc45e00cabc90311b6aa795084",
    "scripts/dev/build-homekit-wheelhouse.sh": "75a3a114ef0d5659a38d9336d32a40b343f285f84d7289a2f8781741339d19ad",
    "scripts/stage-homekit-wheels.py": "15309e976a03cd66747dca2e865c4d5a0ab8b6f880a98db1debe09f10b1fc298",
    "usr/local/sbin/sa02m-daemon-access.sh": "f2895538f2c17363572196968bf2a8cc1588e20ea4d458bd494b555f8ae2fda0",
    "usr/local/sbin/sa02m-homeconnect-web-trigger.sh": "4986fa834316b01f1cf8e903222359b8c4d2c6825fb6e5244b6ae931daddc480",
    "usr/local/sbin/sa02m-homekit-web-trigger.sh": "536e5f94970879aed6dc45b857741aed1f2e4227b034076fdacbecd443384872",
    "usr/local/sbin/sa02m-optional-transition.py": "cb30a6f7f7dfcc0153f7878d4a8fec3368394301b48041751bd67dc8d9197a02",
    "www/network_config/cgi-bin/sa02m_homeconnect_api.cgi": "0934089d9811e61cb2083c87bc56ae32f90c27559ef2edd7f96896fbff5c2549",
    "www/network_config/cgi-bin/sa02m_homekit_api.cgi": "e349877a1ba14845ccf1b3e4a111940e53e70bb722a5269008a142df19bd3c43"
  },
  "installation_profiles": {
    "pyca_51_0_1": {
      "scripts/06-alice.sh": "40d2ef3edd1cfb09d1a6cde9d401789d74ab11a766cc34265fb1aed00aefde47",
      "scripts/06b-rules.sh": "7a629e70cce22343a83a28d4c1e4518f4838e68522ff488d83abaaf64d244446",
      "scripts/lib.sh": "5b919fc10b03db2774f276536fc936188c12ce238637fce705b80d298247161a"
    }
  },
  "invalidate_if": [
    "wheel, ELF, SBOM or resolved dependencies change",
    "effective unit, interpreter, product sources, adjacent producer, peer import origins or supported service profile change",
    "donor 136 ceases to meet observed absent snapshot or another target is included",
    "version range, full live upstream catalogue, external CVE bytes or candidate data changes",
    "new/unknown records or unverifiable evidence require fresh assessment"
  ],
  "legacy_ranges": {
    "bounded_0_or_1_x_affected": 443,
    "canonicalization": "Sort the list of {id,range} rows by the bytes of each row serialized with UTF-8, sorted dictionary keys, ensure_ascii=False, separators=(comma,colon); serialize the sorted list in the same way, without trailing newline.",
    "conclusion": "outside affected version for the pinned 313-record archive and OpenSSL 4.1.1",
    "count": 445,
    "distinct_cves": 236,
    "other_records": [
      {
        "conclusion": "separate historical FIPS Object Module lineage",
        "id": "CVE-2007-5502",
        "range": {
          "lessThan": "fips-1.1.2",
          "status": "affected",
          "version": "fips-1.1.1",
          "versionType": "custom"
        }
      },
      {
        "conclusion": "explicit unaffected singleton 1.1.0",
        "id": "CVE-2016-2183",
        "range": {
          "status": "unaffected",
          "version": "1.1.0"
        }
      }
    ],
    "rows_sha256": "13d1841850fbe1665496e888d4f8e233bf51bce2bef9835e80f8d54f712c1544"
  },
  "package_files_sha256": "09f4f673b70c7b2c0f0e338497de54eff82182a895a3de1bb24bc2daf16b71c0",
  "product_files_sha256": "ddc11c4106d9c0a257f4f00849b9ef8a8c5b167e381aaf6892e293c0221710d4",
  "records": [],
  "schema": 2,
  "scope": "Exact optional HomeKit ARM payload and verified absent factory module on target 136",
  "upstream_archive_sha256": "9536ee90113351c54bb7cec8d3c2759f731e6b9d20b6565e02821653de484cc0",
  "upstream_compared_semver_ranges": 411,
  "upstream_records": 313
}
```
