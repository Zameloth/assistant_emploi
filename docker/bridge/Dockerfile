# Proton Mail Bridge headless, construit depuis les sources de Proton à la version `version`.
# Proton ne publie pas d'image ; celle de la communauté (shenxn/protonmail-bridge) n'est plus
# publiée sur Docker Hub depuis avril 2025 (3.19.0) et son Dockerfile exige BuildKit. Celui-ci
# marche avec le builder classique. Les modes d'emploi (`init`, `--cli`) suivent sa documentation.
FROM debian:sid-slim AS build

ARG version

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates git golang build-essential libsecret-1-dev pkg-config \
        libfido2-dev libcbor-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --depth 1 --branch "${version}" https://github.com/ProtonMail/proton-bridge.git /build
WORKDIR /build
RUN make build-nogui

FROM debian:sid-slim

EXPOSE 25/tcp
EXPOSE 143/tcp

RUN apt-get update \
    && apt-get install -y --no-install-recommends socat pass gnupg libsecret-1-0 libfido2-1 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY gpgparams entrypoint.sh /protonmail/
COPY --from=build /build/bridge /build/proton-bridge /protonmail/

ENTRYPOINT ["bash", "/protonmail/entrypoint.sh"]
