FROM ghcr.io/srl-labs/vrnetlab-base:0.3.0 AS runtime

COPY labcontainers-guest /labcontainers-guest
COPY launcher.py /launch.py
COPY --from=labcontainers-common interfaces.py /interfaces.py
RUN chmod 0755 /labcontainers-guest /launch.py

EXPOSE 5000 10000-10099
ENTRYPOINT ["uv", "run", "/launch.py"]

# Publish --target runtime without licensed guest media or Packer credentials.
# Consumers bind their own prepared qcow2 at the container root using the
# native Containerlab Binds API. The default target embeds the Packer output,
# supplied as the labcontainers-disk build context.
FROM runtime AS image
ARG IMAGE
ARG WINDOWS_VERSION
ARG OS_BUILD
ARG ISO_SHA256
ARG VIRTIO_WIN_VERSION
ARG SOURCE_REVISION
RUN test -n "$IMAGE" && test -n "$WINDOWS_VERSION" && test -n "$OS_BUILD" && \
    test -n "$ISO_SHA256" && test -n "$VIRTIO_WIN_VERSION" && test -n "$SOURCE_REVISION"
COPY --from=labcontainers-disk ${IMAGE} /${IMAGE}
LABEL appmana.labcontainers.revision="${SOURCE_REVISION}" \
      appmana.labcontainers.windows-version="${WINDOWS_VERSION}" \
      appmana.labcontainers.windows-build="${OS_BUILD}" \
      appmana.labcontainers.windows-iso-sha256="${ISO_SHA256}" \
      appmana.labcontainers.virtio-win-version="${VIRTIO_WIN_VERSION}"
