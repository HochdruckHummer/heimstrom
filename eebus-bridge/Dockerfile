# Go wird nativ für die Zielarchitektur cross-kompiliert (schnell, kein Emulator nötig)
FROM --platform=$BUILDPLATFORM golang:1-bookworm AS build
ARG TARGETOS TARGETARCH
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY *.go ./
RUN CGO_ENABLED=0 GOOS=$TARGETOS GOARCH=$TARGETARCH go build -trimpath -ldflags="-s -w" -o /eebus-bridge .

FROM gcr.io/distroless/static-debian12
COPY --from=build /eebus-bridge /eebus-bridge
ENTRYPOINT ["/eebus-bridge"]
