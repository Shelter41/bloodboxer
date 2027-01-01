FROM ubuntu:24.04 AS build
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates clang curl python3 libc6-dev linux-libc-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY package.blood ./
COPY scripts/setup.sh scripts/toolchains.sha256 scripts/
RUN ./scripts/setup.sh
COPY *.blood kvm_linux.c snapshot.h persist.h smp_linux.h api_linux.h ./
COPY scripts/ scripts/
COPY tests/ tests/
ARG BUILDARCH
RUN if [ "$BUILDARCH" = amd64 ]; then ./scripts/test.sh; else ./scripts/test.sh --emulated; fi && clang -static -Os tests/init.c -o build/init

FROM ubuntu:24.04
COPY --from=build /src/build/bloodboxer /usr/local/bin/bloodboxer
ENTRYPOINT ["/usr/local/bin/bloodboxer"]
CMD ["--help"]
