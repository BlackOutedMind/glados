# HTTPS for Open WebUI

Browsers only allow the microphone on HTTPS pages, so Call Mode needs this. Caddy runs on the management server, in front of Open WebUI, and only on your network. Your current `http://` address keeps working.

Caddy signs the certificate itself, because public certificates need a domain name. Each device has to trust Caddy once.

## Install

1. On the management server, in this folder, with the port Open WebUI uses now:

   ```bash
   echo 'OPENWEBUI_ADDRESS=192.168.1.110:<port>' > .env
   docker compose up -d
   ```

   If something already uses port 443, add `HTTPS_PORT=8443` to `.env` and put `:8443` after the address below.

2. Copy out the certificate to trust:

   ```bash
   docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt glados-ca.crt
   ```

3. Send `glados-ca.crt` to each device you'll talk to her from, and trust it there:

   | Device | Where |
   | --- | --- |
   | Chrome or Chromium on Linux, NixOS included | Settings > Privacy and security > Security > Manage certificates, import it as an authority |
   | Firefox | Settings > Privacy & Security > View Certificates > Authorities > Import, tick "identify websites" |
   | Android | Settings, search for "CA certificate", install it |
   | iPhone, iPad | Open the file, install the profile in Settings, then turn it on in General > About > Certificate Trust Settings |
   | Windows | Open the file, install it in "Trusted Root Certification Authorities" |
   | macOS | Add it in Keychain Access and set it to "Always Trust" |

   Restart the browser afterwards.

4. Open `https://192.168.1.110`, sign in, open a GLaDOS chat and press the voice mode button.

Only share `glados-ca.crt`. The private key stays in the `data` volume: anyone who has it can pose as any website to devices that trust this certificate. Don't delete that volume, or every device has to trust a new certificate. This one lasts ten years, and Caddy renews the rest by itself.

## Settings in `.env`

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENWEBUI_ADDRESS` | none, required | Where Open WebUI answers now. Not `localhost`, which is the Caddy container itself |
| `SITE_IP` | `192.168.1.110` | The management server |
| `SITE_NAME` | `glados.home.arpa` | Also works, once your router's DNS points that name at the management server |
| `HTTPS_PORT` | `443` | |
