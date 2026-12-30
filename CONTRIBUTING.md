# Developing Bloodboxer

Run `./scripts/test.sh` from the project root. Changes to the KVM binding or
execution loop also need `./scripts/test-kvm.sh` on x86-64 Linux. Report the CPU,
kernel, compiler version and which suites actually ran. For Linux boot changes, run `./scripts/test-linux.sh --tcg` and repeat with
`--kvm` on the hardware runner. Keep simulated results
separate from measurements on hardware.

Keep VM policy in Blood and the C boundary limited to Linux ABI operations.
Cover each new guest-visible behavior with a positive case and a failure case.
Keep the simulator out of production binaries. Use synthetic test guests.
Exclude host identifiers, memory dumps, credentials and generated artifacts
from changes and bug reports.

For a compiler update, change the toolchain pin and platform checksums together.
Compare both archives with the publisher's release metadata, then run both suites.

After updating the Intel benchmark JSON files, run `./scripts/plot-benchmarks.py`
with [uv](https://docs.astral.sh/uv/) installed to regenerate the README charts.
Check the tables and image descriptions against the new results.
