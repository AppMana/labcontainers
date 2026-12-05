# Offline toolbox for checking Windows installation media before Packer uses
# it. The ISO and the trust anchors are bind-mounted read-only at run time.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN apt-get update && \
    apt-get install -y --no-install-recommends osslsigncode 7zip wimtools openssl curl ca-certificates && \
    rm -rf /var/lib/apt/lists/*
COPY --chmod=0755 verify-media.sh /usr/local/bin/verify-media
ENTRYPOINT ["/usr/local/bin/verify-media"]
