{
  pkgs ? import <nixpkgs> { },
}:
let
  pythonEnv = pkgs.python3.withPackages (ps: with ps; [
    pyqt6
    pandas
    numpy
    matplotlib
    requests
    openpyxl
  ]);
in
pkgs.mkShell {
  packages = with pkgs; [
    typst
    pythonEnv
  ];
}
