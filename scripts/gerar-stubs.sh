#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# GERAÇÃO DOS STUBS gRPC
# ---------------------------------------------------------------------------
# Gera, a partir de api/minigrid.proto, os módulos que cliente e servidor
# usam para falar. O código gerado NÃO é versionado: o contrato versionado é
# o .proto, e código gerado no git só rende conflito de merge sem informação.
#
#   ./scripts/gerar-stubs.sh
#
# Precisa rodar depois de clonar o repositório e a cada mudança no .proto.
# O README diz isso, e o workflow de CI roda este script antes dos testes.
# ---------------------------------------------------------------------------
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"

DESTINO="minigrid/api_gerada"

# Usa o Python do venv quando ele existe, para a versão do protobuf ser a
# mesma que os testes importam.
if [ -x .venv/bin/python ]; then
  PY=.venv/bin/python
else
  PY=python3
fi

mkdir -p "$DESTINO"

"$PY" -m grpc_tools.protoc \
  -I api \
  --python_out="$DESTINO" \
  --grpc_python_out="$DESTINO" \
  --pyi_out="$DESTINO" \
  api/minigrid.proto

# O protoc gera `import minigrid_pb2 as ...` no arquivo _grpc, um import
# absoluto que só funcionaria se o diretório de destino estivesse no sys.path.
# Como aqui ele é um pacote, o import tem de ser relativo. Esta é uma
# limitação conhecida do gerador de Python, não um erro de configuração.
if [[ "$(uname -s)" == "Darwin" ]]; then
  SED_INPLACE=(-i '')
else
  SED_INPLACE=(-i)
fi
sed "${SED_INPLACE[@]}" \
  's/^import minigrid_pb2 as/from . import minigrid_pb2 as/' \
  "$DESTINO/minigrid_pb2_grpc.py"

# O __init__.py é versionado (ver .gitignore); recriar se faltar.
cat > "$DESTINO/__init__.py" <<'EOF'
"""Stubs gRPC gerados a partir de api/minigrid.proto.

NÃO EDITE nada deste pacote à mão. Regenerar com ./scripts/gerar-stubs.sh
"""
EOF

echo "stubs gerados em $DESTINO:"
ls -1 "$DESTINO"
