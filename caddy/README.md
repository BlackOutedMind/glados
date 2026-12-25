# HTTPS for Open WebUI

Browsers only allow the microphone on HTTPS pages, so Call Mode needs one. If you already reach Open WebUI over HTTPS some other way, such as a tunnel, Call Mode works there and you can skip this. Caddy runs on the management server, in front of Open WebUI. It gets a normal certificate for a name under your domain, so there's nothing to install on your devices.

**She stays on your home network.** The name points at a private address that can't be reached from the internet, and no router port is opened. Caddy proves the domain is yours by making a temporary DNS record at Cloudflare. Your current `http://` address keeps working.

The examples use `glados.example.com`. Use your own domain instead.

## Install

1. In Cloudflare, under the domain's DNS records, add:

   | Type | Name | IPv4 address | Proxy status |
   | --- | --- | --- | --- |
   | A | `glados` | `192.168.1.110` | DNS only (grey cloud) |

2. In Cloudflare, create an API token under My Profile > API Tokens. The "Edit zone DNS" template fits. Give it `Zone > DNS > Edit` and `Zone > Zone > Read`, for this one domain only.

3. On the management server, create `.env` in this folder. Git ignores it, so your domain and token stay out of the repo.

   ```bash
   SITE_NAME=glados.example.com
   CLOUDFLARE_API_TOKEN=<token>
   OPENWEBUI_ADDRESS=192.168.1.140:6700
   ```

   ```bash
   chmod 600 .env
   docker compose up -d --build
   docker compose logs -f     # wait for "certificate obtained successfully"
   ```

   It listens on port 8443, because 443 is taken on that server. `HTTPS_PORT` in `.env` changes it.

4. Open `https://glados.example.com:8443` at home, sign in, open a GLaDOS chat and press the voice mode button.

Caddy renews the certificate by itself, so keep the token valid.

## If it doesn't work

- **The name doesn't resolve at home:** some routers block public names that point at private addresses ("DNS rebind protection"). Allow the domain there, or add the name to your home DNS server.
- **No certificate:** the log says why. "Invalid request headers" or an authentication error means the token is wrong or lacks a permission.
- **Opening `https://192.168.1.110:8443` fails:** the certificate is for the name only.

## Good to know

- Anyone can look up the name and see that it points at `192.168.1.110`, and certificate names are listed publicly. That doesn't let them in. To keep the address out of public DNS, skip step 1 and add the name to your home DNS server.
- `OPENWEBUI_ADDRESS` can't be `localhost`, which is the Caddy container itself.
