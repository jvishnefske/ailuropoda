{
  description = "ailuropoda: protobuf schema to TinyCBOR C code generator";

  # Pinned to an exact nixpkgs revision so every tool version used by the
  # gates (python, protoc, ruff, gcc, cmake, tinycbor) is fixed by flake.lock.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/f1e5c356f35d07e7b71a6b5e6c9338e0b029e0c0";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          packages = [
            (pkgs.python3.withPackages (
              ps: with ps; [
                protobuf
                grpcio-tools
                jinja2
                cbor2
                hypothesis
                pytest
                pytest-cov
                coverage
                build
                setuptools
              ]
            ))
            pkgs.ruff
            pkgs.shellcheck
            pkgs.protobuf
            pkgs.cmake
            pkgs.gcc
            pkgs.gcovr
            pkgs.pkg-config
            pkgs.tinycbor
          ];
        };
      });
    };
}
