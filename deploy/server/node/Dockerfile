FROM ubuntu:24.04 AS build
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        autoconf automake bison build-essential ca-certificates cmake curl file git gperf \
        libboost-dev libtool ninja-build patch pkg-config python3 xz-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY build-source.sh /build-source.sh
RUN --mount=type=bind,source=prepared,target=/run/pinned-inputs,ro sh /build-source.sh

FROM ubuntu:24.04
LABEL org.opencontainers.image.revision="5d52c63a0ce19bbb60f0dda7e9f3bd90f931fb1a" \
      org.firopq.libsparkpq.revision="ef8049057a91af243dcd6a16ee65d738edea8fdd"
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 firo \
    && useradd --uid 10001 --gid 10001 --home-dir /var/lib/firo --no-create-home --shell /usr/sbin/nologin firo \
    && install -d -m 0700 -o 10001 -g 10001 /var/lib/firo \
    && install -m 0600 -o 10001 -g 10001 /dev/null /var/lib/firo/.volume-initialized
COPY --from=build /opt/node/bin/ /usr/local/bin/
COPY --from=build /opt/node/revisions /usr/local/share/firopq/revisions
COPY --chmod=0755 run-node.sh verify-node.sh /usr/local/bin/
RUN firod -version && firo-cli -version
USER 10001:10001
ENV HOME=/var/lib/firo
WORKDIR /var/lib/firo
ENTRYPOINT ["/usr/local/bin/run-node.sh"]
