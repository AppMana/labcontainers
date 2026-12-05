.PHONY: generate generate-containerlab generate-cloud-init test build windows-images

generate-cloud-init:
	bash scripts/generate-cloud-init.sh

generate-containerlab:
	bash scripts/generate-containerlab.sh

generate:
	PATH="$${HOME}/go/bin:$${PATH}" protoc -I . --go_out=. --go_opt=paths=source_relative --go-grpc_out=. --go-grpc_opt=paths=source_relative api/v1/labcontainers.proto
	protoc -I api/v1 --python_out=python/labcontainers api/v1/labcontainers.proto

test:
	go test ./...
	python3 -m py_compile python/labcontainers/*.py
	python3 -m unittest discover -s python/tests -v

build:
	mkdir -p bin
	go build -trimpath -o bin/labd ./cmd/labd
	go build -trimpath -o bin/labctl ./cmd/labctl
	CGO_ENABLED=0 go build -trimpath -o bin/labcontainers-guest ./cmd/labcontainers-guest

# Build every Windows Server release from pinned evaluation media and boot each.
windows-images: build
	python3 -I images/windows-server/build.py qualify $$(python3 -I -c 'import json; print(*json.load(open("images/windows-server/versions.json"))["versions"])')
