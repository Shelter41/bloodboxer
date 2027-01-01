# Developing Bloodboxer

Run `./scripts/test.sh` from the project root. The Linux API tests require Python 3. Changes to the KVM binding or
execution loop also need `./scripts/test-kvm.sh` on x86-64 Linux. Report the CPU,
kernel, compiler version and which suites actually ran. For Linux boot changes, run `./scripts/test-linux.sh --tcg` and repeat with
`--kvm` on the hardware runner. Keep simulated results
separate from measurements on hardware.

Include Firecracker in every performance comparison. Run both VMMs on the
same host with the same guest inputs, memory, vCPU count and measurement
boundaries. Record both binary hashes, the Firecracker version and any
configuration differences. Include earlier Bloodboxer builds as additional
controls. If an operation has no equivalent, flag that limitation and
compare the closest shared end-to-end workload. Firecracker is only a
development reference and must stay out of runtime dependencies.

Keep VM policy, KVM requests and descriptor ownership in Blood. Document
any addition to the [native boundary](docs/development.md#linux-abi-checks-and-remaining-native-code).
Review generated kernel constants against the Linux headers and check
snapshot compatibility in both directions after a layout change.
Keep queue scratch bounded. Exercise queue changes through the in-memory
layers in `queue_tests.blood`. Use allocation budgets for hot paths
and test wrappers. Measure any inlining cost on KVM. Keep the Linux simulation and hardware
checks for behavior at the ABI boundary.
Cover each new guest-visible behavior with a positive case and a failure case.
Keep the simulator out of production binaries. Use synthetic test guests.
Exclude host identifiers, memory dumps, credentials and generated artifacts
from changes and bug reports.

For a compiler update, change the toolchain pin and platform checksums together.
Compare both archives with the publisher's release metadata, then run both suites.

After updating the Intel benchmark JSON files, run `./scripts/plot-benchmarks.py`
with [uv](https://docs.astral.sh/uv/) installed to regenerate the [benchmark charts](benchmarks/README.md).
Check the tables and image descriptions against the new results.
