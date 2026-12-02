#!/bin/sh
# Both longruns up, gerbil past its config fetch (its HTTP server starts only after it),
# traefik answering /ping on the web entrypoint.
for svc in gerbil traefik; do
  /package/admin/s6/command/s6-svstat "/run/s6-rc/servicedirs/${svc}" | grep -q '^up' || exit 1
done
wget -qO /dev/null -T 3 http://127.0.0.1:3004/healthz || exit 1
wget -qO /dev/null -T 3 http://127.0.0.1/ping || exit 1
