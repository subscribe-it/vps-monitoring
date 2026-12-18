#!/usr/bin/env python3
"""Sprawdza zasady stacku: zero publikowanych portów, zero configów Swarma,
cudze montowania tylko :ro, limity na każdej usłudze."""
import sys

import yaml

CUDZE_ZAPISYWALNE = {"/var/run/docker.sock"}


def etykiety(blok):
    """Labelki w obu kształtach: lista "klucz=wartość" (compose) albo mapa (po
    `docker stack config`). Bez tego kontrola porównywała jabłka z gruszkami."""
    if isinstance(blok, dict):
        return ["%s=%s" % (k, v) for k, v in blok.items()]
    return [str(x) for x in (blok or [])]


def srodowisko(blok):
    """Environment w obu kształtach: lista "KLUCZ=wartość" albo mapa."""
    if isinstance(blok, dict):
        return {str(k): "" if v is None else str(v) for k, v in blok.items()}
    wynik = {}
    for el in blok or []:
        tekst = str(el)
        klucz, sep, wartosc = tekst.partition("=")
        if sep:
            wynik[klucz] = wartosc
    return wynik


def main() -> int:
    uslugi = yaml.safe_load(open("/tmp/rendered.yml", encoding="utf-8"))
    comp = uslugi["services"]
    bledy: list[str] = []

    opublikowane = [(n, s["ports"]) for n, s in comp.items() if s.get("ports")]
    if opublikowane:
        bledy.append(f"publikowane porty w: {opublikowane}")

    if uslugi.get("configs"):
        bledy.append("użyto Docker Swarm configs (mają być w obrazach)")

    # Backup VentiPlan konfiguruje health-ping (konsument BACKUP_SERVICE/
    # BACKUP_SUCCESS_REGEX); discovery ich nie używa i nie może ich przechwytywać.
    health_env = srodowisko((comp.get("health-ping") or {}).get("environment"))
    discovery_env = srodowisko((comp.get("discovery") or {}).get("environment"))
    for klucz, oczekiwane in (
        ("BACKUP_SERVICE", "ventiplan-api_db-backup"),
        ("BACKUP_SUCCESS_REGEX", "zakończono pomyślnie"),
    ):
        if health_env.get(klucz) != oczekiwane:
            bledy.append(
                f"health-ping: {klucz}={health_env.get(klucz)!r}, oczekiwano {oczekiwane!r}"
            )
        if klucz in discovery_env:
            bledy.append(f"discovery: nie powinno mieć {klucz} (należy do health-ping)")

    for nazwa, s in comp.items():
        for wol in s.get("volumes") or []:
            if isinstance(wol, dict) and wol.get("type") == "bind":
                if wol.get("source") in CUDZE_ZAPISYWALNE and not wol.get("read_only"):
                    bledy.append(f"{nazwa}: {wol['source']} zamontowany bez :ro")
        if nazwa not in ("auth", "panel"):
            if not (s.get("deploy") or {}).get("resources", {}).get("limits"):
                bledy.append(f"{nazwa}: brak limitów zasobów")

        # Labelki Traefika MUSZĄ być w deploy.labels. Przy `docker stack deploy`
        # labelki z poziomu usługi trafiają do KONTENERÓW, a provider swarm czyta
        # labelki USŁUGI — wtedy Traefik nie widzi żadnego routera, domena zwraca
        # 404 z domyślnym certyfikatem, a `docker stack config` i walidacja YAML
        # przechodzą bez słowa. Zmierzone na produkcji 2026-09-22.
        if any("traefik." in l for l in etykiety(s.get("labels"))):
            bledy.append(f"{nazwa}: labelki traefik.* na poziomie usługi "
                         f"(mają być w deploy.labels, inaczej provider swarm ich nie widzi)")

        w_deploy = etykiety((s.get("deploy") or {}).get("labels"))
        if any("traefik." in l for l in w_deploy) and not any(l.startswith("traefik.enable=true") for l in w_deploy):
            bledy.append(f"{nazwa}: labelki Traefika bez traefik.enable=true")

        # Odwołania do middleware BEZ sufiksu `@provider`. Zmierzone na tym rojniku:
        # nasze odwołania z `@swarm` dawały w Traefiku „middleware does not exist"
        # (router wywalony → domena 404), a działające aplikacje — także te
        # odwołujące się do middleware z innej usługi — używają nazwy bez sufiksu.
        for etykieta in w_deploy:
            if ".middlewares=" in etykieta and "@" in etykieta.split("=", 1)[1]:
                bledy.append(f"{nazwa}: odwołanie do middleware z sufiksem @provider "
                             f"({etykieta.split('=', 1)[1]}) — na tym rojniku działają nazwy bez sufiksu")

    if bledy:
        for b in bledy:
            print(f"  ✗ {b}")
        return 1
    print("  ✓ wszystkie zasady stacku spełnione")
    return 0


if __name__ == "__main__":
    sys.exit(main())
