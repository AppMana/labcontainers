#!/bin/bash
# Check Windows installation media against pinned Microsoft trust anchors.
#
# Inputs (read-only mounts):  /media.iso, /roots/*.crt (DER)
# Environment:
#   ROOT_SHA256S   space-separated SHA256 digests of the accepted root files
#   IMAGE_NAME     install.wim image NAME the unattend file selects
#   IMAGE_VERSION  expected Major.Minor.Build.SPBuild of that image
#
# Every file is verified at its RFC 3161 timestamp, the time Windows uses for
# timestamped Authenticode, with revocation checked against CRLs fetched from
# the distribution points named in the certificates themselves. Files without
# a timestamp are rejected rather than checked at an invented time.
set -euo pipefail

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"

for digest in $ROOT_SHA256S; do
  match=
  for root in /roots/*.crt; do
    if [[ $(sha256sum "$root" | cut -d' ' -f1) == "$digest" ]]; then match=$root; fi
  done
  [[ -n $match ]] || { echo "pinned root $digest is missing" >&2; exit 1; }
  openssl x509 -inform DER -in "$match" >> roots.pem
  echo "ROOT $digest $(openssl x509 -inform DER -in "$match" -noout -subject)"
done

7z e -y -o"$work/media" /media.iso setup.exe bootmgr.efi efi/boot/bootx64.efi sources/install.wim >/dev/null
for name in setup.exe bootmgr.efi bootx64.efi install.wim; do
  [[ -s media/$name ]] || { echo "$name is missing from the ISO" >&2; exit 1; }
done

index=$(wiminfo media/install.wim | awk -v want="$IMAGE_NAME" '
  /^Index:/ {i=$2} /^Name:/ {sub(/^Name: */, ""); if ($0 == want) print i}')
[[ $index =~ ^[0-9]+$ ]] || { echo "install.wim has no image named $IMAGE_NAME" >&2; exit 1; }
info=$(wiminfo media/install.wim "$index")
field() { sed -n "s/^$1: *//p" <<<"$info" | head -1; }
version="$(field 'Major Version').$(field 'Minor Version').$(field Build).$(field 'Service Pack Build')"
[[ $version == "$IMAGE_VERSION" ]] || { echo "image $IMAGE_NAME is $version, expected $IMAGE_VERSION" >&2; exit 1; }
echo "IMAGE index=$index name=$IMAGE_NAME version=$version edition=$(field 'Edition ID') installation=$(field 'Installation Type')"

wimlib-imagex extract media/install.wim "$index" --no-acls --dest-dir="$work/os" \
  /Windows/System32/ntoskrnl.exe /Windows/System32/winload.efi /Windows/System32/ci.dll \
  /Windows/servicing/TrustedInstaller.exe >/dev/null

# Microsoft serves CRLs as application/octet-stream, which osslsigncode's own
# fetcher rejects, so distribution points are fetched here. A chain only
# reveals its next distribution point once the previous level verifies, so
# repeat until no new one appears.
fetch_crl() {
  local url=$1 pem
  pem="crl-$(sha256sum <<<"$url" | cut -c1-16).pem"
  if [[ ! -s $pem ]]; then
    curl -fsSL --retry 3 -o "$pem.der" "$url"
    openssl crl -inform DER -in "$pem.der" -out "$pem"
  fi
  echo "$pem"
}

verify() {
  local file=$1 label=$2 out stamp when kind url known=" " args=() status
  out=$(osslsigncode verify -CAfile roots.pem -TSA-CAfile roots.pem -ignore-cdp -in "$file" 2>&1 || true)
  stamp=$(sed -n 's/^\tTimestamp time: //p' <<<"$out" | head -1)
  [[ -n $stamp ]] || { echo "$out" >&2; echo "$label has no Authenticode timestamp" >&2; return 1; }
  when=$(date -u -d "$stamp" +%s)
  while :; do
    status=0
    out=$(osslsigncode verify -CAfile roots.pem -TSA-CAfile roots.pem -ignore-cdp -time "$when" \
          "${args[@]}" -in "$file" 2>&1) || status=$?
    local added=0
    while read -r kind url; do
      [[ $known == *" $url "* ]] && continue
      known+="$url "
      if [[ $kind == tsa ]]; then args+=(-TSA-CRLfile "$(fetch_crl "$url")"); else args+=(-CRLfile "$(fetch_crl "$url")"); fi
      added=1
    done < <(sed -n -e "s/^Ignored TSA's CRL distribution point: /tsa /p" \
                    -e 's/^Ignored CRL distribution point: /code /p' <<<"$out")
    [[ $added == 1 ]] || break
  done
  if [[ $status != 0 ]] || ! grep -qx 'Succeeded' <<<"$out" ||
     ! grep -qx 'Signature CRL verification: ok' <<<"$out" ||
     ! grep -qx 'Timestamp Server Signature CRL verification: ok' <<<"$out"; then
    echo "$out" >&2
    echo "$label failed Authenticode verification" >&2
    return 1
  fi
  echo "SIGNED $label signer=\"$(sed -n 's/^\t\tSubject: .*CN=//p' <<<"$out" | tail -1)\" timestamp=\"$stamp\" sha256=$(sha256sum "$file" | cut -d' ' -f1)"
}

verify media/setup.exe setup.exe
verify media/bootmgr.efi bootmgr.efi
verify media/bootx64.efi efi/boot/bootx64.efi
for path in Windows/System32/ntoskrnl.exe Windows/System32/winload.efi Windows/System32/ci.dll Windows/servicing/TrustedInstaller.exe; do
  verify "os/$(basename "$path")" "install.wim:$index:$path"
done
echo VERIFIED
