# Wdrożenie krok po kroku

## 0. Wymagania wstępne

- rekord DNS: `monitoring` **A** → `57.129.41.248` (i opcjonalnie `www.monitoring`),
- sieć `traefik-public` istnieje (jest — używana przez edge),
- na hoście działa edge `portainer-edge-gateway` z resolverem ACME `letsencrypt`,
- dostęp do Portainera z prawem tworzenia stacków.

## 1. Widoczność obrazów w ghcr.io

Repozytorium jest prywatne, więc **paczki ghcr są domyślnie prywatne**. Wybierz jedną drogę:

- **A (prościej):** po pierwszym udanym buildzie ustaw każdą paczkę
  `vps-monitoring-*` na **Public** (GitHub → Packages → wybrana paczka → Package settings → Change visibility),
- **B:** dodaj w Portainerze **Registry** dla `ghcr.io` (użytkownik GitHub + PAT z `read:packages`).

Bez tego Portainer nie pobierze obrazów i usługi utkną w `preparing`.

## 2. Token do repozytorium (dla stacku z Git)

GitHub → Settings → Developer settings → **Fine-grained token**:
- Repository access: tylko `subscribe-it/vps-monitoring`
- Permissions: **Contents: Read-only**

## 3. Utworzenie stacku w Portainerze

1. **Stacks → Add stack**, nazwa: **`monitoring`**
2. Build method: **Repository**
   - Repository URL: `https://github.com/subscribe-it/vps-monitoring`
   - Repository reference: `main`
   - Compose path: `docker-compose.yml`
   - Credentials: token z punktu 2
3. **Environment variables** → wklej kompletną listę z `env.portainer.example`
   i uzupełnij wartości (patrz niżej, co musisz zdobyć).
4. **Deploy the stack**.

## 4. Skąd wziąć wartości env

Najprościej: uruchom `scripts/przygotuj-env.sh` — dopyta o wartości, wygeneruje
hash hasła (i sprawdzi, że pasuje do hasła), wylosuje brakujące sekrety i wypisze
gotowy blok do wklejenia w Portainera. Poniżej to samo ręcznie.

| Zmienna | Skąd |
| --- | --- |
| `PANEL_AUTH_PASSWORD_HTPASSWD` | `docker run --rm httpd:2.4-alpine htpasswd -nbB admin 'HASŁO'` → w Portainerze podwój każdy `$` |
| `GRAFANA_ADMIN_PASSWORD` | Twoje hasło (min. 12 znaków) |
| `NTFY_TOPIC`, `NTFY_TOKEN` | konto na ntfy.sh → *Access tokens*; temat to długi losowy ciąg |
| `SMTP_*`, `ALERT_EMAIL_TO` | Twój SMTP (OVH: `ssl0.ovh.net:465`, `SMTP_SECURE=true`) |
| `HC_PING_ALL_OK`, `HC_PING_MONITORING`, `HC_PING_BACKUP` | healthchecks.io → trzy checki typu **Simple**: `vps-all-ok` (5 min/5 min), `monitoring-alive` (5 min/5 min), `backup-ventiplan` (1 dzień/2 h) → skopiuj ping URL-e |
| `NOTIFIER_TOKEN` | dowolny długi losowy ciąg |

### 4a. Sekret metryk API VentiPlan (`ventiplan_metrics_token`)

Token chroni endpoint `GET /api/operations/metrics` w API VentiPlan. To
zewnętrzny sekret Swarma współdzielony przez stack `monitoring` (149) i stack
`ventiplan-api` (133) — nie wpisuj jego wartości do repo ani do env stacka.
Token musi mieć 32–256 znaków z klasy `[A-Za-z0-9_-]` (base64url), bez znaku
nowej linii na końcu. Przykład utworzenia (wartość zostaje tylko na hoście):

```bash
openssl rand -base64 32 | tr '+/' '-_' | tr -d '=\n' > ./ventiplan-metrics-token
docker secret create ventiplan_metrics_token ./ventiplan-metrics-token
rm -f ./ventiplan-metrics-token
```

Potem:

1. W stacku `ventiplan-api` (133) dodaj zewnętrzny sekret `ventiplan_metrics_token`
   (montowany jako `/run/secrets/ventiplan_metrics_token`) i zmienną
   `VENTIPLAN_METRICS_TOKEN_FILE=/run/secrets/ventiplan_metrics_token`.
2. W stacku `monitoring` (149) Prometheus montuje ten sam sekret pod
   `/run/secrets/ventiplan_metrics_token`; job `ventiplan-api` scrapuje
   `tasks.ventiplan-api_ventiplan-api:3100/api/operations/metrics` w sieci
   `traefik-public`.
3. Po redeployu obu stacków sprawdź `up{job="ventiplan-api"} == 1` i np.
   `ventiplan_worker_ready{worker="documents"} == 1` w Prometheusie.

Sekret `ventiplan_metrics_token` musi istnieć w Swarmie przed redeployem stacka
149 — zewnętrzny sekret wymusza to już przy `docker stack deploy` (sam Prometheus
wystartuje z brakującym plikiem, ale scrape metryk i `promtool check config`
wymagają `/run/secrets/ventiplan_metrics_token`).

## 5. Sterowanie stackiem z Akcji (zalecane)

Publiczny webhook stacka da się utworzyć **tylko w UI** Portainera (API 2.33 nie ma
trasy tworzącej webhook stacka — sprawdzone w źródłach i na żywym Portainerze).
Dlatego zalecana droga to klucz API, który pozwala z Akcji zrobić więcej:

1. Portainer → **My account → Access tokens → Add access token** → skopiuj token.
2. GitHub → repo → Settings → Secrets → Actions:
   - **`PORTAINER_URL`** — `https://portainer.subscribeit.pl` (sprawdzone: publicznie
     dostępne, certyfikat Let's Encrypt, API 2.33.3 — dokładnie ta wersja, na której
testowałem skrypt). Adres z portem też działa: `https://57.129.41.248:9443`.
   - **`PORTAINER_API_KEY`** — token z punktu 1.
3. Uruchom workflow **Portainer (stack monitoring)** z akcją `check` — powie, czy
   stack istnieje, czy działa i **na jaki plik compose wskazuje**.

> **Uwaga, częsta pułapka:** ścieżkę compose ustawia się **tylko przy tworzeniu
> stacka**. Jeśli stack wskazuje np. na `portainer-complete-stack.yml` (stara
> nazwa, usunięta z repo), to redeploy się nie powiedzie, a API tego nie poprawi —
> trzeba usunąć stack i utworzyć go ponownie z `Compose path: docker-compose.yml`.
> Workflow `Portainer (stack monitoring)` → `check` wykrywa to i mówi wprost.

Od tego momentu każdy push do `main` przechodzi przez:
`validate` → `build images` → **redeploy stacku przez API Portainera** →
`smoke test (oczekiwany kod 401)`.

Tryb zapasowy (jeśli wolisz webhook): stack → **Webhooks → Add webhook** → URL do
sekretu `PORTAINER_MONITORING_WEBHOOK`. Workflow użyje go tylko wtedy, gdy nie ma
`PORTAINER_URL`/`PORTAINER_API_KEY`.

Opcjonalnie dodaj `NOTIFIER_TOKEN` (ten sam co w env), żeby dostawać powiadomienie
o nieudanym deployu.

## 6. Weryfikacja po wdrożeniu

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://monitoring.subscribeit.pl/          # oczekiwane 401
docker service ls | grep monitoring                                                  # 13 usług; Duplicati może być `starting` podczas pierwszego przebiegu
docker service logs --tail 50 monitoring_discovery
```
I w przeglądarce: `https://monitoring.subscribeit.pl/` → login z punktu 4 → panel
powinien pokazać zielone kafelki.

## 7. Pierwsza doba

1. Sprawdź, czy przyszedł e-mail z healthchecks.io, gdy tymczasowo zatrzymasz
   `health-ping` (`docker service scale monitoring_health-ping=0` — **własny stack**,
   nic innego to nie dotyka). Po teście wróć do `1`.
2. Wyślij testowy alert na telefon (Alertmanager API) — procedura w `docs/RUNBOOK.md`.
3. Sprawdź backup VentiPlan: domyślne wartości repo to
   `BACKUP_SERVICE=ventiplan-api_db-backup` i
   `BACKUP_SUCCESS_REGEX=zakończono pomyślnie` (linia z
   `[db-backup HH:MM:SS] zakończono pomyślnie (...)` w logach usługi
   `ventiplan-api_db-backup`). Upewnij się, że `GET /backup.json` w health-ping
   zwraca `state: ok`, a log kopii kończy się zielono. `PING_IGNORED_CHECKS`
   pozostaje bez zmian (`backup,restore_test`); po jednym zielonym przebiegu
   usuń z niego `backup` w env stacka 149 (zostaw `restore_test` do pierwszego
   drillu odtworzenia), żeby ping `all_ok` do healthchecks.io uwzględniał
   świeżość kopii. Zmiany w repo i tak trzeba potwierdzić w env stacka 149:
   `CRITICAL_STACKS=ventiplan-web,ventiplan-api,ventiplan-parser,jpolski_na6_pl_prod,star-sign,bugsink,portainer-edge-gateway`,
   `BACKUP_SERVICE=ventiplan-api_db-backup`,
   `BACKUP_SUCCESS_REGEX=zakończono pomyślnie`.

## 8. Typowe problemy

| Objaw | Przyczyna | Rozwiązanie |
| --- | --- | --- |
| Usługi w `preparing`, `no suitable node` | prywatne obrazy ghcr | patrz punkt 1 |
| Wszystkie ścieżki zwracają 404 | middleware `monitoring-mon-auth@swarm` nie istnieje | sprawdź logi `monitoring_auth`; w razie potrzeby zmień odwołanie na `mon-auth@swarm` |
| Panel zwraca 502 | `auth` nie wstał (brak/niepoprawny hash) | `docker service logs monitoring_auth` |
| Brak certyfikatu | rekord DNS jeszcze się nie propaguje | `dig +short monitoring.subscribeit.pl` |
