# Operator commands for Pixelfed (deployment itself is Argo CD: apps/brietzke-photos.yaml).
KUBECTL ?= kubectl --context admin@olympians
ARTISAN := $(KUBECTL) -n pixelfed exec deploy/pixelfed -c web -- php artisan

.PHONY: admin passport-keys instance-actor

# user:admin toggles: running it again on an admin removes the privilege. It asks to confirm.
admin: ## Toggle admin for a user: make admin ACCOUNT=<username> (log in once through Pocket ID first)
	@test -n "$(ACCOUNT)" || { echo "usage: make admin ACCOUNT=<pixelfed username>" >&2; exit 1; }
	printf 'yes\n' | $(KUBECTL) -n pixelfed exec -i deploy/pixelfed -c web -- php artisan user:admin $(ACCOUNT)

passport-keys: ## Create the Passport (OAuth for mobile apps) keys in the storage volume, once; never overwrites
	@if $(KUBECTL) -n pixelfed exec deploy/pixelfed -c web -- test -f storage/oauth-private.key; then \
		echo "Passport keys exist"; \
	else \
		$(ARTISAN) passport:keys; \
	fi

instance-actor: ## Create the instance's ActivityPub actor (once, after turning federation on)
	$(ARTISAN) instance:actor
