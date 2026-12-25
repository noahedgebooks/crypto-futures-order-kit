# Verify a release before you run it

The only official place for the Windows program is the publisher's GitHub Releases page:
<https://github.com/noahedgebooks/crypto-futures-order-kit>.

## What to check

1. Each release lists the SHA-256 of `NoahEdgeKit-<version>-windows.zip` in its **release notes** and attaches a
   `SHA256SUMS` file. Check the value against both. The download page of any other site is not enough on its own.
2. In Windows, open the folder with the download, type `cmd` in the address bar, press Enter, and run:

   ```bat
   certutil -hashfile NoahEdgeKit-<version>-windows.zip SHA256
   ```

3. Compare all 64 hexadecimal characters with the release notes and with `SHA256SUMS` (ignore spaces and letter case).
   If they differ, do not run the file. Delete it and tell the publisher.

## What this does and does not prove

- A matching hash shows your copy is the file the publisher listed. It does not prove the program is safe, and it
  cannot help if the release page itself is replaced; use only the official GitHub address above.
- Not done yet: Windows code signing (Authenticode) and a GitHub build attestation. Until they exist, Windows may show
  an "unknown publisher" warning. This page will say so when they are added; nothing here claims them today.
