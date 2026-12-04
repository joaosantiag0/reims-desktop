#!/usr/bin/env bash
# Funções compartilhadas para registrar/remover domínios via API do nameserver.
set -euo pipefail

: "${ADMIN_API_URL:?ADMIN_API_URL is required}"
: "${TRAEFIK_API_KEY:?TRAEFIK_API_KEY is required}"
: "${TRAEFIK_PROJECT_ID:?TRAEFIK_PROJECT_ID is required}"

nameserver_api_available() {
  local body code
  body=$(mktemp)
  code=$(curl -sS -o "$body" -w "%{http_code}" "${ADMIN_API_URL}/health" 2>/dev/null || echo "000")
  if [ "$code" != "200" ]; then
    rm -f "$body"
    return 1
  fi

  code=$(curl -sS -o "$body" -w "%{http_code}" -G \
    "${ADMIN_API_URL}/api/public/domains" \
    --data-urlencode "project_id=${TRAEFIK_PROJECT_ID}" \
    -H "x-api-key: ${TRAEFIK_API_KEY}" 2>/dev/null || echo "000")
  rm -f "$body"
  # 400 = hostname obrigatório; 404 = domínio inexistente — ambos indicam API ativa
  [ "$code" = "400" ] || [ "$code" = "404" ]
}

wait_for_nameserver_api() {
  local i
  for i in $(seq 1 24); do
    if nameserver_api_available; then
      echo "API do nameserver disponível após ${i} tentativa(s)"
      return 0
    fi
    echo "Aguardando API do nameserver (${i}/24)..."
    sleep 5
  done
  echo "::error::API do nameserver indisponível após 2 minutos" >&2
  return 1
}

urlencode() {
  printf '%s' "$1" | jq -sRr @uri
}

delete_domain_id() {
  local domain_id="$1"
  [ -z "$domain_id" ] || [ "$domain_id" = "null" ] && return 0

  local body code
  body=$(mktemp)
  code=$(curl -sS -o "$body" -w "%{http_code}" -X DELETE \
    "${ADMIN_API_URL}/api/public/domains/${domain_id}" \
    -H "x-api-key: ${TRAEFIK_API_KEY}")

  if [ "$code" = "200" ] || [ "$code" = "404" ]; then
    echo "Domínio removido ou já ausente (id=${domain_id})"
    rm -f "$body"
    return 0
  fi

  echo "Falha ao remover domínio ${domain_id} (HTTP ${code}): $(cat "$body")" >&2
  rm -f "$body"
  return 1
}

lookup_domain_id_by_hostname() {
  local hostname="$1"
  local body code domain_id

  body=$(mktemp)
  code=$(curl -sS -o "$body" -w "%{http_code}" -G \
    "${ADMIN_API_URL}/api/public/domains" \
    --data-urlencode "hostname=${hostname}" \
    --data-urlencode "project_id=${TRAEFIK_PROJECT_ID}" \
    -H "x-api-key: ${TRAEFIK_API_KEY}")

  if [ "$code" = "200" ]; then
    domain_id=$(jq -r '.id // empty' "$body")
    rm -f "$body"
    printf '%s' "$domain_id"
    return 0
  fi

  if [ "$code" = "404" ]; then
    rm -f "$body"
    return 0
  fi

  echo "Falha ao consultar domínio ${hostname} (HTTP ${code}): $(cat "$body")" >&2
  rm -f "$body"
  return 1
}

delete_domain_by_hostname() {
  local hostname="$1"
  local domain_id encoded body code

  domain_id=$(lookup_domain_id_by_hostname "$hostname" || true)
  if [ -n "$domain_id" ]; then
    delete_domain_id "$domain_id" || true
    return 0
  fi

  encoded=$(urlencode "$hostname")
  body=$(mktemp)
  code=$(curl -sS -o "$body" -w "%{http_code}" -X DELETE \
    "${ADMIN_API_URL}/api/public/domains/${encoded}" \
    -H "x-api-key: ${TRAEFIK_API_KEY}")

  if [ "$code" = "200" ] || [ "$code" = "404" ]; then
    echo "Domínio ${hostname} removido ou já ausente"
    rm -f "$body"
    return 0
  fi

  echo "Falha ao remover domínio ${hostname} (HTTP ${code}): $(cat "$body")" >&2
  rm -f "$body"
  return 1
}

register_domain() {
  local hostname="$1"
  local target_url="$2"
  local fallback_id="${3:-}"
  local attempt body code domain_id conflict_id

  delete_domain_by_hostname "$hostname" || true
  if [ -n "$fallback_id" ]; then
    delete_domain_id "$fallback_id" || true
  fi

  for attempt in 1 2 3 4 5; do
    body=$(mktemp)
    code=$(curl -sS -o "$body" -w "%{http_code}" --max-time 30 -X POST \
      "${ADMIN_API_URL}/api/public/domains" \
      -H "x-api-key: ${TRAEFIK_API_KEY}" \
      -H "Content-Type: application/json" \
      -d "{\"project_id\":\"${TRAEFIK_PROJECT_ID}\",\"hostname\":\"${hostname}\",\"target_url\":\"${target_url}\"}")

    if [ "$code" = "201" ]; then
      domain_id=$(jq -r '.id // empty' "$body")
      rm -f "$body"
      if [ -n "$domain_id" ]; then
        printf '%s' "$domain_id"
        return 0
      fi
    fi

    if [ "$code" = "409" ]; then
      echo "Domínio ${hostname} já existe (HTTP 409), removendo e tentando novamente..." >&2
      conflict_id=$(jq -r '.id // empty' "$body")
      rm -f "$body"
      delete_domain_by_hostname "$hostname" || true
      if [ -n "$conflict_id" ]; then
        delete_domain_id "$conflict_id" || true
      elif [ -n "$fallback_id" ]; then
        delete_domain_id "$fallback_id" || true
      fi
      continue
    fi

    if [ "$code" = "404" ] || [ "$code" = "502" ] || [ "$code" = "504" ]; then
      echo "Registro ${hostname} tentativa ${attempt}/5 falhou (HTTP ${code}), aguardando API..." >&2
      rm -f "$body"
      for _ in 1 2 3 4 5 6; do
        nameserver_api_available && break
        sleep 10
      done
      sleep 5
      continue
    fi

    echo "Falha ao registrar domínio ${hostname} (HTTP ${code}): $(cat "$body")" >&2
    rm -f "$body"
    return 1
  done

  echo "Falha ao registrar domínio ${hostname} após 5 tentativas" >&2
  return 1
}
