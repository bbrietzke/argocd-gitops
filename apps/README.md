One Argo CD `Application` manifest per component (`<component>.yaml`). The root Application
(kube-olympians `argocd/overlays/root`) applies every YAML file in this directory. This README is
ignored, because Argo CD only reads `.yaml`, `.yml` and `.json` files.
