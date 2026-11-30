#!/usr/bin/env bash
# Refresh Kerby's expired test-only PKINIT certificates for this test invocation.
set -euo pipefail

project_root=${1:?Kerby project root required}
buildenv=${BUILDENV:-/opt/buildenv}
maven_home=${MAVEN_USER_HOME:-/opt/buildenv/offline-home/.m2}
common="$project_root/kerby-kerb/kerb-common/src/test/resources"
kdc="$project_root/kerby-kdc-test/src/main/resources"
scratch=$(mktemp -d)
restore() {
  for directory in common kdc; do
    for name in cacerttest kdccerttest; do
      if [ -f "$scratch/$directory/$name.pem" ]; then
        cp "$scratch/$directory/$name.pem" "${!directory}/$name.pem"
      fi
    done
  done
  rm -rf "$scratch"
}
trap restore EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

cat > "$scratch/extensions.cnf" <<'EOF'
[ca]
basicConstraints=critical,CA:TRUE
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid:always
[kdc]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,nonRepudiation,keyEncipherment,keyAgreement
extendedKeyUsage=1.3.6.1.5.2.3.5
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid:always
EOF

for directory in common kdc; do
  resource_dir=${!directory}
  mkdir -p "$scratch/$directory"
  cp "$resource_dir/cacerttest.pem" "$scratch/$directory/cacerttest.pem"
  cp "$resource_dir/kdccerttest.pem" "$scratch/$directory/kdccerttest.pem"
  if [ "$directory" = common ]; then
    ca_key="$resource_dir/cakeytest.pem"
    kdc_key="$resource_dir/kdckeytest.pem"
  else
    ca_key="$resource_dir/cakey.pem"
    kdc_key="$resource_dir/kdckey.pem"
  fi
  openssl x509 -x509toreq -in "$resource_dir/cacerttest.pem" \
    -signkey "$ca_key" -out "$scratch/$directory/ca.csr"
  openssl x509 -req -in "$scratch/$directory/ca.csr" \
    -signkey "$ca_key" -days 3650 \
    -extfile "$scratch/extensions.cnf" -extensions ca \
    -out "$resource_dir/cacerttest.pem"
  openssl x509 -x509toreq -in "$resource_dir/kdccerttest.pem" \
    -signkey "$kdc_key" -out "$scratch/$directory/kdc.csr"
  openssl x509 -req -in "$scratch/$directory/kdc.csr" \
    -CA "$resource_dir/cacerttest.pem" -CAkey "$ca_key" \
    -set_serial 2 -days 3650 \
    -extfile "$scratch/extensions.cnf" -extensions kdc \
    -out "$resource_dir/kdccerttest.pem"
  openssl verify -CAfile "$resource_dir/cacerttest.pem" \
    "$resource_dir/kdccerttest.pem"
done

cd "$project_root"
mvn -Dcheckstyle.skip=true -Dspotless.check.skip=true \
  -Dspotless.apply.skip=true -o -Djava.awt.headless=true -B \
  -gs "$buildenv/maven-global-settings.xml" \
  -Dmaven.repo.local="$maven_home/repository" -Dpmd.skip=true \
  clean test
