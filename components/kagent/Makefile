# One-time and operator steps for kagent and Agent Substrate (deployment itself is Argo CD:
# apps/kagent-podcert.yaml, apps/kagent-substrate.yaml, apps/kagent.yaml). See README.md.
CONTEXT     ?= admin@olympians
KUBECTL     ?= kubectl --context $(CONTEXT)
# kubectl-ate v1.0.0 from https://github.com/kagent-dev/substrate/releases/tag/v1.0.0
KUBECTL_ATE ?= kubectl-ate
BOOTSTRAP_NS := kagent-bootstrap
# Internal CAs: ten years, so nothing expires unnoticed after the default one.
CA_VALIDITY ?= 87600h

.PHONY: bootstrap-secrets db-setup

bootstrap-secrets: ## Generate the CA pools and DB passwords and push them into Bitwarden (once; never overwrites)
	$(KUBECTL) create namespace $(BOOTSTRAP_NS) --dry-run=client -o yaml \
		| $(KUBECTL) label --local -f - cost-center=platform -o yaml | $(KUBECTL) apply -f -
	for pool in service-dns-ca-pool pod-identity-ca-pool postgres-ca-pool actor-id-ca-pool; do \
		$(KUBECTL_ATE) --context $(CONTEXT) admin make-ca-pool --ca-id=1 --key-type=ED25519 \
			--validity=$(CA_VALIDITY) --name=$$pool --secret-namespace=$(BOOTSTRAP_NS) || exit 1; \
	done
	$(KUBECTL_ATE) --context $(CONTEXT) admin make-ca-pool --ca-id=1 --key-type=ECDSAP256 \
		--validity=$(CA_VALIDITY) --name=egress-mitm-ca-pool --secret-namespace=$(BOOTSTRAP_NS)
	$(KUBECTL_ATE) --context $(CONTEXT) admin make-jwt-pool --key-id=1 \
		--name=actor-id-jwt-pool --secret-namespace=$(BOOTSTRAP_NS)
	$(KUBECTL) -n $(BOOTSTRAP_NS) create secret generic kagent-db-passwords \
		--from-literal=kagent_owner=$$(openssl rand -hex 24) \
		--from-literal=kagent_readwrite=$$(openssl rand -hex 24) \
		--from-literal=substrate_owner=$$(openssl rand -hex 24) \
		--from-literal=substrate_readwrite=$$(openssl rand -hex 24)
	$(KUBECTL) apply -f bootstrap/pushsecrets.yaml
	$(KUBECTL) -n $(BOOTSTRAP_NS) wait pushsecret --all --for=condition=Ready --timeout=120s
	$(KUBECTL) delete namespace $(BOOTSTRAP_NS)

# Creates (or re-checks) the roles, logins and schemas in cluster00's "kagent" database, with
# upstream's setup scripts (db/, pinned to kagent v1.0.1 and Substrate v1.0.0). Idempotent: it also
# re-sets the four passwords from Bitwarden (db/kagent-db-credentials), so run it after rotating one.
# The passwords go in on stdin, never on a command line.
PRIMARY = $$($(KUBECTL) -n db get cluster cluster00 -o jsonpath='{.status.currentPrimary}')
pw = $$($(KUBECTL) -n db get secret kagent-db-credentials -o jsonpath='{.data.$(1)}' | base64 -d)
PSQL = $(KUBECTL) -n db exec -i $(PRIMARY) -c postgres -- \
	psql --no-psqlrc --set=ON_ERROR_STOP=1 --single-transaction --dbname=kagent --file=-

db-setup: ## Create kagent's and Substrate's PostgreSQL roles and schemas (idempotent)
	{ printf "\\\\set kagent_schema kagent\n\\\\set kagent_owner_role kagent_owner\n\\\\set kagent_owner_user kagent_owner_user\n\\\\set kagent_readwrite_role kagent_readwrite\n\\\\set kagent_readwrite_user kagent_readwrite_user\n"; \
	  printf "\\\\set kagent_owner_password '%s'\n\\\\set kagent_readwrite_password '%s'\n" "$(call pw,kagent_owner)" "$(call pw,kagent_readwrite)"; \
	  cat db/kagent-setup.sql; } | $(PSQL)
	{ printf "\\\\set substrate_schema substrate\n\\\\set substrate_owner_role substrate_owner\n\\\\set substrate_owner_user substrate_owner_user\n\\\\set substrate_readwrite_role substrate_readwrite\n\\\\set substrate_readwrite_user substrate_readwrite_user\n"; \
	  printf "\\\\set substrate_owner_password '%s'\n\\\\set substrate_readwrite_password '%s'\n" "$(call pw,substrate_owner)" "$(call pw,substrate_readwrite)"; \
	  cat db/substrate-setup.sql; } | $(PSQL)

# --- Code review (README.md, "Code review") ---
FORGEJO   = $(KUBECTL) -n forgejo exec deploy/forgejo -c forgejo --
BOT       ?= review-bot
HOOK_URL  := http://code-review.kagent.svc.cluster.local:8080/webhook

.PHONY: code-review-secrets code-review-webhook code-review-mcp-secret code-review-rotate-token

code-review-secrets: ## Create the Forgejo bot user and its token, and push token + webhook secret to Bitwarden (once)
	$(FORGEJO) forgejo admin user create --username $(BOT) --email $(BOT)@noreply.faultycloud.xyz \
		--random-password --must-change-password=false >/dev/null
	$(KUBECTL) create namespace $(BOOTSTRAP_NS) --dry-run=client -o yaml \
		| $(KUBECTL) label --local -f - cost-center=platform -o yaml | $(KUBECTL) apply -f -
	@token=$$($(FORGEJO) forgejo admin user generate-access-token --username $(BOT) \
		--token-name code-review --scopes write:repository,read:issue --raw) && test -n "$$token" && \
	$(KUBECTL) -n $(BOOTSTRAP_NS) create secret generic code-review \
		--from-literal=FORGEJO_TOKEN="$$token" --from-literal=WEBHOOK_SECRET=$$(openssl rand -hex 32) >/dev/null
	$(KUBECTL) apply -f bootstrap/code-review-pushsecret.yaml
	$(KUBECTL) -n $(BOOTSTRAP_NS) wait pushsecret --all --for=condition=Ready --timeout=120s
	$(KUBECTL) delete namespace $(BOOTSTRAP_NS)

# A system webhook: every repository's pull-request events go to the bridge. Uses the admin login
# (Secret forgejo/forgejo-admin) on stdin, never on a command line. Run once code-review/ is synced.
code-review-webhook: ## Register Forgejo's system webhook for pull requests (once)
	@secret=$$($(KUBECTL) -n kagent get secret code-review -o jsonpath='{.data.WEBHOOK_SECRET}' | base64 -d); \
	user=$$($(KUBECTL) -n forgejo get secret forgejo-admin -o jsonpath='{.data.username}' | base64 -d); \
	pass=$$($(KUBECTL) -n forgejo get secret forgejo-admin -o jsonpath='{.data.password}' | base64 -d); \
	{ printf 'user = "%s:%s"\n' "$$user" "$$pass"; \
	  printf 'data = "{\\"type\\":\\"forgejo\\",\\"active\\":true,\\"events\\":[\\"pull_request\\"],\\"config\\":{\\"url\\":\\"%s\\",\\"content_type\\":\\"json\\",\\"secret\\":\\"%s\\"}}"\n' "$(HOOK_URL)" "$$secret"; } \
	| curl -sS -f -K - -H 'Content-Type: application/json' -X POST https://git.faultycloud.xyz/api/v1/admin/hooks \
		| python3 -c 'import json,sys; h=json.load(sys.stdin); print("webhook", h["id"], h["type"], h["events"], h["config"]["url"])'

# A second token for review-bot, read-only (read:repository), for the code reviewer's Forgejo MCP
# server (code-review/forgejo-mcp.yaml).
code-review-mcp-secret: ## Create review-bot's read-only token for the MCP server and push it to Bitwarden (once)
	$(KUBECTL) create namespace $(BOOTSTRAP_NS) --dry-run=client -o yaml \
		| $(KUBECTL) label --local -f - cost-center=platform -o yaml | $(KUBECTL) apply -f -
	@token=$$($(FORGEJO) forgejo admin user generate-access-token --username $(BOT) \
		--token-name forgejo-mcp --scopes read:repository --raw) && test -n "$$token" && \
	$(KUBECTL) -n $(BOOTSTRAP_NS) create secret generic forgejo-mcp --from-literal=GITEA_ACCESS_TOKEN="$$token" >/dev/null
	$(KUBECTL) apply -f bootstrap/forgejo-mcp-pushsecret.yaml
	$(KUBECTL) -n $(BOOTSTRAP_NS) wait pushsecret --all --for=condition=Ready --timeout=120s
	$(KUBECTL) delete namespace $(BOOTSTRAP_NS)

# Replaces review-bot's bridge token (Bitwarden kagent/code-review/FORGEJO_TOKEN) with a new one,
# e.g. to change its scopes (write:repository for reviews, read:issue for the coverage comments),
# then refreshes the bridge. The old token stays valid: delete it under review-bot's
# Settings → Applications, or with the admin API (DELETE /users/review-bot/tokens/<name>, Sudo).
code-review-rotate-token: ## Issue a new bridge token for review-bot and replace it in Bitwarden
	$(KUBECTL) create namespace $(BOOTSTRAP_NS) --dry-run=client -o yaml \
		| $(KUBECTL) label --local -f - cost-center=platform -o yaml | $(KUBECTL) apply -f -
	@token=$$($(FORGEJO) forgejo admin user generate-access-token --username $(BOT) \
		--token-name code-review-$$(date +%Y%m%d%H%M) --scopes write:repository,read:issue --raw) && test -n "$$token" && \
	$(KUBECTL) -n $(BOOTSTRAP_NS) create secret generic code-review-token --from-literal=FORGEJO_TOKEN="$$token" >/dev/null
	$(KUBECTL) apply -f bootstrap/code-review-token-pushsecret.yaml
	$(KUBECTL) -n $(BOOTSTRAP_NS) wait pushsecret --all --for=condition=Ready --timeout=120s
	$(KUBECTL) delete namespace $(BOOTSTRAP_NS)
	$(KUBECTL) -n kagent annotate externalsecret code-review force-sync=$$(date +%s) --overwrite
	sleep 15
	$(KUBECTL) -n kagent rollout restart deploy/code-review
