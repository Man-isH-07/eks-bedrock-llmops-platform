# Argo CD SSO with AWS IAM Identity Center (SAML + MFA)

When running on Amazon EKS in production, replace the static Argo CD `admin` password with **AWS IAM Identity Center** so engineers sign in with corporate **AWS MFA** and map directly to Argo CD RBAC roles.

## 1. Create the SAML 2.0 Application in AWS IAM Identity Center
1. Open **AWS IAM Identity Center** → **Applications** → **Add application** → **Add custom SAML 2.0 application**.
2. Name it `argocd-eks-platform` and assign your AWS groups (e.g., `Platform-Admins`, `App-Developers`).
3. Under **Application metadata**, set:
   - **Application ACS URL:** `https://<YOUR-ARGOCD-DOMAIN>/api/dex/callback`
   - **Application SAML audience:** `https://<YOUR-ARGOCD-DOMAIN>/api/dex/callback`
4. Under **Attribute mappings**, map:
   - `Subject` → `${user:email}` (`emailAddress`)
   - `groups` → `${user:groups}` (or pass group IDs)
5. Download the **IAM Identity Center SAML metadata file** (note the `SSO URL`, `Issuer URL`, and X.509 certificate).

## 2. Configure Dex in `argocd-cm`
Add the SAML connector to the `argocd-cm` ConfigMap (do **not** commit real certificates or secrets to public Git):

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: argocd-cm
  namespace: argocd
data:
  url: https://<YOUR-ARGOCD-DOMAIN>
  dex.config: |
    connectors:
      - type: saml
        id: aws-sso
        name: AWS IAM Identity Center
        config:
          ssoURL: https://portal.sso.<REGION>.amazonaws.com/saml/assertion/<APP_ID>
          caData: <BASE64_ENCODED_IDP_CERT>
          redirectURI: https://<YOUR-ARGOCD-DOMAIN>/api/dex/callback
          usernameAttr: email
          emailAttr: email
          groupsAttr: groups
```

## 3. Map AWS Groups in `argocd-rbac-cm`
```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: argocd-rbac-cm
  namespace: argocd
data:
  policy.default: role:readonly
  policy.csv: |
    g, <AWS_PLATFORM_ADMINS_GROUP_ID>, role:admin
    g, <AWS_AI_DEVS_GROUP_ID>, role:readonly
```

## 4. Verify
- Open `https://<YOUR-ARGOCD-DOMAIN>` → click **LOG IN VIA AWS IAM IDENTITY CENTER**.
- Complete AWS MFA → you are logged into Argo CD with least-privilege RBAC.
- Once verified, disable the static `admin` account in `argocd-cm` (`admin.enabled: "false"`).
