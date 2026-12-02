# BlendGate Headless CI Container (Ubuntu 24.04 + Blender 5.2 LTS / 5.3 + BlendGate CLI)
# Build:
#   docker build -f templates/docker/Dockerfile -t blendgate:latest .
# Run:
#   docker run --rm -v "$PWD:/workspace" blendgate:latest batch /workspace/assets --profile unreal-static-prop --incremental --workers 4

FROM ubuntu:24.04

ARG BLENDER_VERSION=5.2.0
ARG BLENDER_MAJOR_MINOR=5.2
ENV DEBIAN_FRONTEND=noninteractive \
    BLENDER_EXECUTABLE=/opt/blender/blender \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl xz-utils \
    libx11-6 libxi6 libxrender1 libxfixes3 libxxf86vm1 libgl1 libglu1-mesa libsm6 libxkbcommon0 \
    && rm -rf /var/lib/apt/lists/*

# Install headless Blender (bundles CPython + NumPy)
RUN mkdir -p /opt/blender \
    && curl -fsSL "https://download.blender.org/release/Blender${BLENDER_MAJOR_MINOR}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" \
       | tar -xJ --strip-components=1 -C /opt/blender \
    && /opt/blender/blender --version

WORKDIR /opt/blendgate
COPY pyproject.toml README.md ./
COPY src ./src

# Install BlendGate directly into Blender's bundled Python so zero extra runtime is required
RUN /opt/blender/${BLENDER_MAJOR_MINOR}/python/bin/python3* -m pip install --no-cache-dir . \
    && ln -sf /opt/blender/${BLENDER_MAJOR_MINOR}/python/bin/blendgate /usr/local/bin/blendgate

WORKDIR /workspace
ENTRYPOINT ["blendgate"]
CMD ["--help"]
