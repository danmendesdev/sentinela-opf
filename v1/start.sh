#!/usr/bin/env bash
# Sobe o Sentinela no loopback e no IP do meshnet da NordVPN (interface nordlynx).
# Não escuta em 0.0.0.0: a aplicação não tem login e não deve ficar exposta na rede local.
#
# O meshnet não segura a subida. O IP visto na nordlynx fica guardado em $ESTADO/ip_mesh (o meshnet
# dá um IP fixo a cada aparelho). Sem IP na interface, o serviço escuta no último IP guardado com
# IP_FREEBIND e passa a responder por ele quando o meshnet voltar, sem reiniciar. Sem IP nenhum
# conhecido, sobe só no loopback.
#
# Variáveis: SENTINELA_PORTA (padrão 8765).
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
export PATH="$HOME/.local/bin:$PATH"

PORTA="${SENTINELA_PORTA:-8765}"
ESTADO="${XDG_STATE_HOME:-$HOME/.local/state}/sentinela-opf"
ARQUIVO_MESH="$ESTADO/ip_mesh"
IP_MESH_VALIDO='^100\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'

# O `|| true` é obrigatório: sem IP, o grep falha e, com pipefail + set -e, o script morreria calado.
ip_mesh() {
    ip -4 -o addr show dev nordlynx 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | grep -E -m1 "$IP_MESH_VALIDO" || true
}

if (exec 3<>"/dev/tcp/127.0.0.1/$PORTA") 2>/dev/null; then
    echo "Já tem um processo escutando na porta $PORTA (provavelmente o serviço sentinela-opf)." >&2
    echo "Para reiniciar: systemctl --user restart sentinela-opf | logs: journalctl --user -u sentinela-opf -f" >&2
    exit 1
fi

MESH="$(ip_mesh)"
if [[ -n "$MESH" ]]; then
    mkdir -p "$ESTADO"
    printf '%s\n' "$MESH" > "$ARQUIVO_MESH"
elif [[ -f "$ARQUIVO_MESH" ]]; then
    MESH="$(grep -E -m1 "$IP_MESH_VALIDO" "$ARQUIVO_MESH" || true)"
    if [[ -n "$MESH" ]]; then
        echo "Meshnet sem IP na nordlynx: escutando no último IP conhecido ($MESH), que responde quando o meshnet voltar." >&2
    fi
fi
if [[ -z "$MESH" ]]; then
    echo "Meshnet sem IP na nordlynx e nenhum IP anterior guardado: subindo só no loopback." >&2
    echo "Ative o meshnet (nordvpn set meshnet on) e reinicie: systemctl --user restart sentinela-opf" >&2
fi

uv sync --frozen --quiet
if [[ ! -f data/sentinela.db ]]; then
    uv run sentinela seed
fi

ARGUMENTOS=(--host 127.0.0.1 --porta "$PORTA")
if [[ -n "$MESH" ]]; then
    ARGUMENTOS+=(--host-mesh "$MESH")
fi
exec uv run sentinela servir "${ARGUMENTOS[@]}"
