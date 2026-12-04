# Optional HomeKit OpenSSL review, 4 December 2026

The exact ARMv7 wheel for cryptography 51.0.1 contains OpenSSL 4.1.1. The
source freeze covers the optional bridge, adjacent imports, unit and install
recipes. The wheel manifest includes the two CPython 3.12 distributions.
The release gate verifies the actual ARM wheel directory and the donor's
fresh absence receipt. Installed optional bridges also require native origin
and distribution evidence in the device inventory.

The integrated installer now reports a failed Node-RED refresh after the
HomeKit installation step. The two updated Alice client modules distinguish
live float samples from cached reports and order pending events around a
disconnect. Their import graphs and the HomeKit installation recipe are
unchanged. The product manifest records both client modules and the review
records the integrated installer hash.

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
  "builder_inputs_sha256": "b489b00c24d2abf88b8fcadc5dec42d21209eba33452ac3d9565eca2c3870572",
  "extra_source_files": {
    "etc/sa02m-homekit/sa02m-homekit.conf": "7ef6ec23074899765c6e9aed2266b87d1d8ad38f7b4782857efe926cd61ba5f2",
    "install.sh": "cad02d1761a4a5b03b522ead358f6a52d6d0d95b9bc2309baaf64937d9eb09e4",
    "opt/sa02m-python-manager/runtime.json": "8ad85d03c88ed132522553419af522460a16ae8d931260cd08a7b9f5ba1dfd6d",
    "scripts/dev/build-homekit-wheelhouse.sh": "75a3a114ef0d5659a38d9336d32a40b343f285f84d7289a2f8781741339d19ad",
    "scripts/stage-homekit-wheels.py": "15309e976a03cd66747dca2e865c4d5a0ab8b6f880a98db1debe09f10b1fc298"
  },
  "installation_profiles": {
    "pyca_51_0_1": {
      "scripts/06-alice.sh": "40d2ef3edd1cfb09d1a6cde9d401789d74ab11a766cc34265fb1aed00aefde47",
      "scripts/06b-rules.sh": "7a629e70cce22343a83a28d4c1e4518f4838e68522ff488d83abaaf64d244446",
      "scripts/lib.sh": "15741e168d7e0f19828feec0d4bfd808c7daad65917eea8126d5f94102710e34"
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
  "product_files_sha256": "08d0ac96d24f1030ff249f52f1ea3a5e9af1bc8736d9fe3f54d6f76f70a51a18",
  "records": [],
  "schema": 2,
  "scope": "Exact optional HomeKit ARM payload and verified absent factory module on target 136",
  "upstream_archive_sha256": "9536ee90113351c54bb7cec8d3c2759f731e6b9d20b6565e02821653de484cc0",
  "upstream_compared_semver_ranges": 411,
  "upstream_records": 313
}
```
