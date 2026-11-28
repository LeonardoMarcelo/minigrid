#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# COMPARAÇÃO DOS AMBIENTES DE VIRTUALIZAÇÃO
# ---------------------------------------------------------------------------
# O requisito D pede para "indicar qual interface cada ambiente está imitando e
# comparar seu custo de inicialização e isolamento". A interface é argumento,
# e está na tabela abaixo. O CUSTO é medição, e sai deste script.
#
# A mesma tarefa roda nos quatro ambientes, com a mesma entrada. O que varia é
# só o ambiente — então a diferença de tempo é dele.
#
#   ./scripts/medir-ambientes.sh > /tmp/tabela.md
# ---------------------------------------------------------------------------
set -uo pipefail
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ"

REPETICOES="${REPETICOES:-3}"
NATIVA="$(uname -m)"
EMULADA="x86_64"; [ "$NATIVA" = "x86_64" ] && EMULADA="aarch64"
PLATAFORMA_EMULADA="linux/amd64"; [ "$NATIVA" = "x86_64" ] && PLATAFORMA_EMULADA="linux/arm64"
PLATAFORMA_NATIVA="linux/arm64"; [ "$NATIVA" = "x86_64" ] && PLATAFORMA_NATIVA="linux/amd64"

# Tarefa de referência: determinística, sem sorteio, mesma carga sempre.
TAREFA='
def e_primo(n):
    if n < 2: return False
    if n < 4: return True
    if n % 2 == 0: return False
    d = 3
    while d * d <= n:
        if n % d == 0: return False
        d += 2
    return True
print(sum(1 for n in range(2, 60000) if e_primo(n)))
'

mediana() {
  # Mediana e não média: uma medição isolada em máquina carregada distorce a
  # média, e o que interessa aqui é o comportamento típico.
  sort -n | awk '{v[NR]=$1} END {print (NR%2) ? v[(NR+1)/2] : (v[NR/2]+v[NR/2+1])/2}'
}

medir_contêiner() {
  local plataforma="$1" i inicio fim
  for i in $(seq 1 "$REPETICOES"); do
    inicio=$(python3 -c 'import time;print(time.perf_counter())')
    docker run --rm --platform "$plataforma" python:3.12-slim \
      python -c "$TAREFA" >/dev/null 2>&1 || { echo "erro"; return 1; }
    fim=$(python3 -c 'import time;print(time.perf_counter())')
    python3 -c "print(f'{($fim - $inicio):.3f}')"
  done | mediana
}

medir_jvm() {
  local java i inicio fim
  for java in /opt/homebrew/opt/openjdk@21/bin/java \
              /usr/lib/jvm/java-21-amazon-corretto/bin/java \
              "$(command -v java 2>/dev/null || true)"; do
    [ -n "$java" ] && [ -x "$java" ] && break
  done
  [ -z "${java:-}" ] && { echo "n/d"; return; }

  local tmp; tmp="$(mktemp -d)"
  cat > "$tmp/Primos.java" <<'JAVA'
public class Primos {
  static boolean ePrimo(int n) {
    if (n < 2) return false;
    if (n < 4) return true;
    if (n % 2 == 0) return false;
    for (int d = 3; (long) d * d <= n; d += 2) if (n % d == 0) return false;
    return true;
  }
  public static void main(String[] a) {
    int c = 0;
    for (int n = 2; n < 60000; n++) if (ePrimo(n)) c++;
    System.out.println(c);
  }
}
JAVA
  ( cd "$tmp" && "${java%/java}/javac" Primos.java >/dev/null 2>&1 )
  for i in $(seq 1 "$REPETICOES"); do
    inicio=$(python3 -c 'import time;print(time.perf_counter())')
    "$java" -Xmx256m -cp "$tmp" Primos >/dev/null 2>&1
    fim=$(python3 -c 'import time;print(time.perf_counter())')
    python3 -c "print(f'{($fim - $inicio):.3f}')"
  done | mediana
  rm -rf "$tmp"
}

echo "<!-- gerado por scripts/medir-ambientes.sh; host: $NATIVA; mediana de $REPETICOES execuções -->"
echo
echo "| Ambiente | Interface imitada | Tempo total (s) | Isolamento |"
echo "|---|---|---|---|"

t="$(medir_contêiner "$PLATAFORMA_NATIVA")"
echo "| Contêiner Docker, $NATIVA nativo | chamadas de sistema do Linux | $t | namespaces + cgroups; kernel compartilhado |"

t="$(medir_contêiner "$PLATAFORMA_EMULADA")"
echo "| Contêiner Docker, $EMULADA sob QEMU | conjunto de instruções $EMULADA | $t | idem, mais tradução binária instrução a instrução |"

t="$(medir_jvm)"
echo "| JVM no host | bytecode JVM + biblioteca padrão | $t | ClassLoader e teto de heap; compartilha SO e sistema de arquivos |"

echo "| Contêiner Docker, aarch64 nativo (Graviton) | chamadas de sistema do Linux | medir na EC2-B | namespaces + cgroups |"
echo
echo "Observações:"
echo "- O tempo inclui inicialização E execução, porque é o que o usuário espera."
echo "- A linha do Graviton é medida na EC2-B; rode este script lá por SSM."
echo "- A emulação é lenta pela TRADUÇÃO de instruções, não pela arquitetura:"
echo "  em um host $NATIVA quem paga é $EMULADA, e na AWS a relação se inverte."
