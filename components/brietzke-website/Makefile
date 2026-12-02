# brietzke.me deploys: set the site image tag in overlays/olympians, commit and push. Argo CD
# (apps/brietzke-website.yaml) rolls it out within ~3 minutes (its git poll interval).
IMAGE   := harbor.faultycloud.xyz/brietzke-me/website
OVERLAY := overlays/olympians

.PHONY: deploy

deploy: ## Deploy the site at TAG (a commit's sha12, printed by the Forgejo build job)
	@test -n "$(TAG)" || { echo "usage: make deploy TAG=<sha12>  (printed by the Forgejo build job)" >&2; exit 1; }
	cd $(OVERLAY) && kustomize edit set image $(IMAGE)=$(IMAGE):$(TAG)
	git add $(OVERLAY)/kustomization.yaml
	git commit -m "brietzke-website: deploy $(TAG)"
	git push
