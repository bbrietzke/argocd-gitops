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
	$(KUBECTL) create namespace $(BOOTSTRAP_NS)
	$(KUBECTL) label namespace $(BOOTSTRAP_NS) cost-center=platform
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
