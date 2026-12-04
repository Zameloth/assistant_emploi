# Proton Mail Bridge headless, construit depuis les sources de Proton (tag `version`, commit
# `commit` vérifié). Proton ne publie pas d'image ; celle de la communauté (shenxn/protonmail-bridge)
# n'est plus publiée sur Docker Hub depuis avril 2025 (3.19.0) et son Dockerfile exige BuildKit.
# Celui-ci marche avec le builder classique. Go 1.26.x : celui que go.mod de Bridge exige, pour
# que le build ne télécharge pas de toolchain.
FROM golang:1.26-bookworm@sha256:ea47ee45f1284d60f9cc09cb2c3bb4f508c256b640bd8bb30342ff13d1adcb52 AS build

ARG version
ARG commit

RUN apt-get update \
    && apt-get install -y --no-install-recommends libsecret-1-dev libfido2-dev libcbor-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --depth 1 --branch "${version}" https://github.com/ProtonMail/proton-bridge.git /build \
    && test "$(git -C /build rev-parse HEAD)" = "${commit}"
WORKDIR /build
RUN make build-nogui

FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e

EXPOSE 25/tcp
EXPOSE 143/tcp

RUN apt-get update \
    && apt-get install -y --no-install-recommends socat pass gnupg libsecret-1-0 libfido2-1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Pas de root : le compte de Bridge et son coffre vivent dans le home, sur le volume du compose.
RUN useradd --system --uid 10001 --create-home --home-dir /home/bridge bridge

COPY gpgparams entrypoint.sh /protonmail/
COPY --from=build /build/bridge /build/proton-bridge /protonmail/

USER bridge
ENV HOME=/home/bridge
ENTRYPOINT ["bash", "/protonmail/entrypoint.sh"]
