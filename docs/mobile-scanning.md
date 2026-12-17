# Scan product barcodes with Android or iPhone

Use **Chrome on Android** or **Safari on iPhone**. You can scan directly in Qoyma on the phone or use the phone camera to fill an open receipt on the computer. Use the phone's built-in Camera app for the pairing QR. Use the camera inside Qoyma for the 13-digit product barcode.

## Connect the phone to the isolated demo

If this Qoyma installation already has a trusted HTTPS address, use that address and skip the local certificate setup. For the Windows stock demo, the phone needs the computer's LAN address over HTTPS. The existing `http://localhost:8788` opens on the computer. On the phone, `localhost` points back to the phone itself. Browser camera access requires a secure connection and site permission. [MDN camera access requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia#privacy_and_security)

1. Connect the computer and phone to the same private Wi-Fi network.
2. Follow the [Windows setup](../README.md#run-locally-on-windows) to install dependencies. From the repository root, start the desktop app with `.\Start-Demo.ps1 -DatabaseName stock-demo.sqlite3`. This creates the scanner database on first use. Leave the app running.
3. Open a second PowerShell window in the repository root and start the HTTPS scanner.

```powershell
.\Start-PhoneScanner.ps1
```

The launcher detects the current Wi-Fi IPv4 address, prepares its HTTPS certificate, and opens the existing `stock-demo.sqlite3` database. Use the **Phone app** or **Desktop receiving** URL printed in the terminal. If your Wi-Fi adapter has a different Windows name, pass `-InterfaceAlias 'your adapter name'`. If you switch networks, stop the server with **Ctrl+C**, run the same command again, and open the newly printed URL on the phone. A phone that already trusts this checkout's CA keeps trusting it after the address changes.

4. On first setup, copy **only** `.scanner-tls/public/qoyma-local-ca.cer` from this checkout to your test phone. Follow the Android or iPhone steps below. Install the certificate only when it comes from your own Qoyma demo.

### Android certificate and camera

1. Open **Settings** and search for **Install a certificate**. A common path is **Security & privacy → More security settings → Encryption & credentials → Install a certificate**. Choose **CA certificate** and select your `qoyma-local-ca.cer` file. Menu labels vary by phone. [Android CA installation](https://developer.android.com/work/versions/android-11) · [Pixel certificate settings](https://support.google.com/pixelphone/answer/2844832?hl=en)
2. In Chrome, open `https://192.168.1.50:8443/app/` using your computer's IPv4 address. When you start scanning, allow camera access for the site. If you previously blocked it, go to **Chrome → Settings → Site settings → Camera**, select the blocked Qoyma address, and allow it. [Chrome camera permissions on Android](https://support.google.com/chrome/answer/2693767?co=GENIE.Platform%3DAndroid&hl=en)

### iPhone certificate and camera

1. Open your certificate file on the iPhone. In **Settings → Profile Downloaded**, tap **Install**. Then open **Settings → General → About → Certificate Trust Settings** and enable full trust for **Qoyma Local Scanner CA**. [Install an iPhone profile](https://support.apple.com/en-us/102400) · [Enable certificate trust](https://support.apple.com/en-us/102390)
2. In Safari, open `https://192.168.1.50:8443/app/` using your computer's IPv4 address. Tap **Allow** when the scanner asks for the camera. If you previously blocked it, open Safari's **Page Menu → Website Settings → Camera** and choose **Ask** or **Allow** for the Qoyma address. [Safari website settings](https://support.apple.com/guide/iphone/iphb01fc3c85/ios)

The HTTPS page should open normally before you sign in. If the browser shows a certificate warning, check that the address matches the generated certificate and that you installed the CA from this checkout.

## Scan directly on the phone

| Task | Open on your HTTPS address | What to do |
| --- | --- | --- |
| **Checkout** | `/app/sell/` as `cashier` | Tap **Scan**, allow the camera, and hold the entire product barcode in view. The item appears in the cart. Tap **Stop** when done. Use **Complete sale** when you want to post the sale. |
| **Receive one product** | `/app/receive/` as `manager` | Tap the camera icon beside **Product**. A recognized barcode fills the product field. Enter the supplier, quantity, purchase price, and batch expiry, then tap **Receive goods** to add the batch to Backroom. |

On a freshly seeded demo, use `Bereke-Shop-2026`. For an existing demo, use your current password. To test the camera without posting stock or a sale, stop once you see the product in the cart or receive form.

## Pair the phone with a desktop receipt

1. On the computer, open the **same HTTPS address** followed by `/receive/` and sign in as `manager`. For a computer that needs to trust the local CA, import the public file you generated into your Windows user root store. [Microsoft certificate import instructions](https://learn.microsoft.com/en-us/powershell/module/pki/import-certificate?view=windowsserver2025-ps)

```powershell
Import-Certificate -FilePath '.scanner-tls\public\qoyma-local-ca.cer' -CertStoreLocation 'Cert:\CurrentUser\Root'
```

2. On **Receive stock**, click **Scan with phone**. On the optional **Open receipt scanner** admin form, click **Connect phone** instead. Keep the desktop receipt tab open.
3. Scan the desktop pairing QR with the iPhone **Camera** app or your Android **Camera** or **Google Lens**. Open the resulting URL in Safari or Chrome. Sign in with the **same manager username** as the desktop, then tap **Turn on camera**. [iPhone QR scanning](https://support.apple.com/en-us/102680) · [Pixel QR scanning](https://support.google.com/pixelcamera/answer/16561572?hl=en)
4. Scan a product barcode inside Qoyma. Wait for **Added to receipt** and check that the line appeared on the computer. For another unit of the same product, move the barcode out of view for about two seconds before scanning again.
5. On the desktop, check the quantities, enter the purchase price and expiry for each batch, and click **Receive goods**. Use **Save** on the admin form. A scan fills the draft. Saving posts the receipt and updates stock.

## Test barcode and troubleshooting

Open this image on the computer or print it. Point the phone at the bars for **Rice 1kg**, EAN-13 **4870000000203**.

![Scannable EAN-13 sample for Rice 1kg](images/phone-scan-test-barcode.png)

- **Windows reports that the IP address cannot be assigned.** Stop the old command and rerun `.\Start-PhoneScanner.ps1`. Open the newly printed URL. If the launcher cannot find an address, check that the Wi-Fi adapter is connected.
- **Phone cannot open Qoyma.** Check that the phone and computer are on the same private network, the address uses the computer's IPv4 and port **8443**, and the HTTPS server is still running. On your own trusted private network, check whether Windows Firewall is blocking inbound TCP 8443. [Microsoft firewall rule guidance](https://learn.microsoft.com/windows/security/operating-system-security/network-security/windows-firewall/rules)
- **Camera opens but the code is missed.** Use the rear camera, steady the phone, and fit the entire barcode and its white margins in the view. If the paired screen offers a **Camera** selector, try another rear lens.
- **Link expired or hidden.** Use **Show pairing link** on the desktop to reveal the current link. Pair again if the session ended. Keep the desktop receipt tab open while scanning.
- **Need to finish without the camera.** On the paired screen, choose **Enter barcode manually → Send code**. In the standalone app, type the 13 digits in the product field.

When the demo ends, use **Turn off camera** or **Disconnect phone**, stop the local HTTPS server, and remove the demo CA from any device on which it was installed.
