# Deploying

The manifests target a single-node **k3s** cluster with its stock Traefik ingress and
`local-path` storage, which is how the app runs on a Raspberry Pi 5. Any Kubernetes with an
ingress controller and a ReadWriteOnce storage class will do with small changes.

```
deploy/
├── k8s/base/          the app: namespace, volume, network policies, api, frontend, ingress
├── k8s/demo/          a separate, self-contained public demo (no secrets, resets nightly)
├── k8s/SECRETS.md     the one secret to create by hand
└── k8s-update.sh      apply the manifests and run a released version (nothing is built)
```

## First deploy

1. Create the namespace and secret: [k8s/SECRETS.md](k8s/SECRETS.md).
2. Write an overlay for your hostname (below), or use the base as-is to try it on
   `tbr.example.com`.
3. On the node, from this repo:
   ```bash
   git checkout v1.0.0
   deploy/k8s-update.sh --version v1.0.0 --overlay ../my-config/tbr/overlay
   ```
4. Create the first admin:
   ```bash
   kubectl exec -it deployment/api -n tbr-app -- \
     python -m app.cli create-admin --username alice --display-name "Alice"
   ```
5. Set the volume's reclaim policy to `Retain` (the command is in
   `k8s/base/api-pvc.yaml`), so deleting the claim can never delete the database.

After that, `deploy/k8s-update.sh --overlay …` applies changes to the manifests or your
overlay and keeps the version that runs.

## Update

With [app-updater](https://github.com/shane-lockhoof07/updater) in the cluster, use the button
in **Administration › Updates**. It needs Secret `tbr-updater` with `TBR_UPDATER_URL` and
`TBR_UPDATER_TOKEN`, and in your overlay a NetworkPolicy that lets the `api` pod reach it. List
the Deployments `api` and `frontend`, and the CronJob `db-backup` both under `cronjobs` and as
`backup_cronjob`.

By hand:

```bash
kubectl -n tbr-app create job --from=cronjob/db-backup before-update   # wait for it
git fetch --tags && git checkout v1.1.0
deploy/k8s-update.sh --version v1.1.0 --overlay ../my-config/tbr/overlay
```

Set `TBR_UPDATE_COMMAND` on the API to your own command (`{version}` is filled in) and the
Updates tab shows it when a release can't be installed with the button.

## Your overlay

Keep it outside this repo; it's where your real hostnames and addresses live.

```yaml
# my-config/tbr/overlay/kustomization.yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - ../../../tbr-app/deploy/k8s/base      # path to this repo's base
patches:
  # Your hostname
  - target: { kind: Ingress, name: tbr }
    patch: |-
      - op: replace
        path: /spec/rules/0/host
        value: books.home.example
  # A self-hosted Immich on the LAN: the app's outbound guard and the
  # NetworkPolicy must both allow it.
  - patch: |-
      apiVersion: apps/v1
      kind: Deployment
      metadata: { name: api, namespace: tbr-app }
      spec:
        template:
          spec:
            containers:
              - name: api
                env:   # merged by name into the base's entries
                  - { name: IMMICH_BASE_URL, value: "http://192.168.1.20:2283" }
                  - { name: OUTBOUND_ALLOW_HOSTS, value: "192.168.1.20,api.model-hub.svc.cluster.local" }
  - target: { kind: NetworkPolicy, name: api }
    patch: |-
      - op: add
        path: /spec/egress/0
        value:
          to: [ { ipBlock: { cidr: 192.168.1.20/32 } } ]
          ports: [ { protocol: TCP, port: 2283 } ]
```

**model-hub** (the home GPU queue) works with the base as-is: the namespace label, the API's
egress rule and `OUTBOUND_ALLOW_HOSTS` are already set. If your overlay replaces
`OUTBOUND_ALLOW_HOSTS`, as above, keep `api.model-hub.svc.cluster.local` in it. Then add the
provider in the UI ([docs/ai-routing.md](../docs/ai-routing.md#local-models-through-model-hub)).

Any other local model server (Ollama on another machine) works like Immich: add its host to
`OUTBOUND_ALLOW_HOSTS` and give it an egress rule for its port.

`deploy/k8s-update.sh` renders with `--load-restrictor=LoadRestrictionsNone`, because the
overlay lives outside this repo.

## Backups

The database is one SQLite file. CronJob `db-backup` copies it to the `tbr-backups` volume every
night at 03:15 UTC and keeps 14 copies, plus the 5 newest made before updates. Bind that volume
to another disk in your overlay. For a copy now:

```bash
kubectl -n tbr-app create job --from=cronjob/db-backup backup-now
```

To go back to a copy, see the top of `k8s/base/db-backup.yaml`.

Photos uploaded in the app are in `/data/uploads` on the `tbr-data` volume, a few hundred KB
each, and are not in these copies. Losing them loses no books, only the picture shown when
reviewing one.

Also keep the `tbr_master_keys` value from the secret. Without it, saved API keys must be
re-entered; books are unaffected.

## Demo

`k8s/demo/demo.yaml` is a separate namespace running with `TBR_DEMO=true`. It has synthetic
data, canned AI answers, no secrets and no persistent volume, and it can reach nothing on
the LAN. See the comments in the file.
