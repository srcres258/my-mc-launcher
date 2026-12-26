{
  description = "Lightweight CLI-first Minecraft launcher orchestrating PortableMC";

  inputs.nixpkgs.url = "https://channels.nixos.org/nixpkgs-26.11/nixexprs.tar.zst";

  outputs =
    { self, nixpkgs }:
    let
      supportedSystems = [
        "x86_64-linux"
        "aarch64-linux"
        "aarch64-darwin"
      ];
      forAllSystems = nixpkgs.lib.genAttrs supportedSystems;
      perSystem =
        system:
        let
          pkgs = import nixpkgs { inherit system; };
          pythonPackages = pkgs.python3Packages;
          package = pythonPackages.buildPythonApplication {
            pname = "my-mc-launcher";
            version = "0.1.0";
            pyproject = true;

            src = pkgs.lib.fileset.toSource {
              root = ./.;
              fileset = pkgs.lib.fileset.unions [
                ./pyproject.toml
                ./src
              ];
            };

            build-system = [ pythonPackages.setuptools ];
            nativeBuildInputs = [ pkgs.makeWrapper ];

            postInstall = ''
              wrapProgram "$out/bin/my-mc-launcher" \
                --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.portablemc ]}
            '';

            meta = {
              description = "CLI frontend that orchestrates PortableMC";
              mainProgram = "my-mc-launcher";
            };
          };
          testSource = pkgs.lib.fileset.toSource {
            root = ./.;
            fileset = pkgs.lib.fileset.unions [
              ./pyproject.toml
              ./src
              ./tests
            ];
          };
          testCheck = pkgs.runCommand "my-mc-launcher-tests" {
            nativeBuildInputs = [
              (pkgs.python3.withPackages (ps: [ ps.pytest ]))
            ];
            inherit testSource;
          } ''
            cp -r "$testSource" source
            chmod -R u+w source
            cd source
            python -m pytest -q
            touch "$out"
          '';
        in
        {
          packages.default = package;
          packages.my-mc-launcher = package;

          apps.default = {
            type = "app";
            program = "${package}/bin/my-mc-launcher";
          };

          checks.default = package;
          checks.tests = testCheck;

          devShells.default = pkgs.mkShell {
            packages = [
              (pkgs.python3.withPackages (ps: [
                ps.pytest
                ps.setuptools
              ]))
              pkgs.git
              pkgs.portablemc
            ];
          };
        };
    in
    {
      packages = forAllSystems (system: (perSystem system).packages);
      apps = forAllSystems (system: (perSystem system).apps);
      checks = forAllSystems (system: (perSystem system).checks);
      devShells = forAllSystems (system: (perSystem system).devShells);
      formatter = forAllSystems (system: nixpkgs.legacyPackages.${system}.nixfmt);
    };
}
