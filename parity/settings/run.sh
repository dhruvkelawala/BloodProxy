#!/bin/zsh
# Proves settings/ against the Go original.
#
#   parity/settings/run.sh [PART...]      parts: schema yaml bcrypt config access management; default all
#
# Go's own tests run unmodified with `-overlay` putting Blood's answers in place of Go's functions, then
# each function is compared with the original on BP_TRIALS (100000) random inputs. The Go checkout and the
# module cache are only read. Go runs in a sandbox with no internet and no credentials.
set -eu
here=${0:A:h}; root=${here:h:h}; go=$root/build/go; go=${go:A}; src=$go/src; work=$root/build/settings; ws=$work/ws; shims=$work/shims
parts=($@)
(( $#parts )) || parts=(schema yaml bcrypt config access management)
mkdir -p $ws $shims $go/tmp
rm -f $work/failures.txt

# A private workspace, so that nobody else's build is touched. The exports join a copy of the package.
mkdir -p $ws/settings
rsync -a --delete --exclude '*_tests.blood' $root/settings/ $ws/settings/
for f in $here/*.blood; do cp $f $ws/settings/$([[ ${f:t} == package.blood ]] && print package.blood || print go_${f:t}); done
print 'Workspace { members: ["settings"] }' > $ws/workspace.blood
cd $ws
rm -f package.lock; blood pkg lock > /dev/null
[[ $parts == schema ]] || blood build settings --emit cdylib -o $work/settings.dylib

symbols=(${(f)"$(grep -ho '@export("[a-z_0-9]*")' $here/*.blood | sed 's/.*"\(.*\)".*/\1/' | sort)"})
decls="" table="" names="" i=0
for s in $symbols; do
  decls+="int64_t $s(const uint8_t *, size_t, uint8_t *, size_t);\n"
  table+="$s, "
  # bp_set_yaml_read is called bpYamlRead in Go.
  names+="\tbp$(perl -e 'print join "", map { ucfirst } split /_/, $ARGV[0]' ${s#bp_set_}) = $i\n"
  i=$((i + 1))
done

# shim NAME PACKAGE [YAML_PREFIX]: a copy of a file from go/ fitted to a Go package.
shim() {
  local out=$shims/$2/$1; mkdir -p $shims/$2
  local y=${3:-} imp=""
  [[ -n $y ]] && imp='"gopkg.in/yaml.v3"'
  IMP=$imp DECLS=$decls TABLE=$table NAMES=$names perl -pe '
    s/^package PKG/package '$2'/; s/^DECLS$/$ENV{DECLS}=~s{\\n}{\n}gr/e; s/TABLE/$ENV{TABLE}/ if /fns\[\]/;
    s/^NAMES$/$ENV{NAMES}=~s{\\n}{\n}gr=~s{\\t}{\t}gr/e; s/YAMLIMPORT/$ENV{IMP}/; s/YAML /'$y'/g;
    s/CPIMPORT/'$2' eq "clientprofiles" ? "" : q{"github.com\/router-for-me\/CLIProxyAPI\/v8\/internal\/clientprofiles"}/e; s/CP /'$2' eq "clientprofiles" ? "" : "clientprofiles."/ge' $here/go/$1.txt > $out
  print -r -- $out
}

typeset -A overlay
write_overlay() {
  local json='{"Replace":{' sep=""
  for k in ${(k)overlay}; do json+="$sep\"$k\":\"$overlay[$k]\""; sep=","; done
  print -r -- "$json}}" > $1
}

export GOFLAGS=-mod=mod
gorun() {
  env -i PATH=$PATH HOME=$go/home TMPDIR=$go/tmp GOTMPDIR=$go/tmp GOMODCACHE="$(go env GOMODCACHE)" GOCACHE="$(go env GOCACHE)" \
    GOFLAGS=-mod=mod GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local BP_TRIALS=${BP_TRIALS:-100000} BP_SEED=${BP_SEED:-0} BP_EXAMPLE=$src/config.example.yaml BP_SCHEMA=${BP_SCHEMA:-} \
    CGO_LDFLAGS="$work/settings.dylib -Wl,-rpath,$work" CGO_LDFLAGS_ALLOW='.*' \
    sandbox-exec -f $go/nonet.sb go test -json -count=1 -p 2 -vet=off -timeout 90m "$@" | python3 $here/tally.py $work/failures.txt $here/known_failures.txt ${(M)@:#.*} || bad=1
}
bad=0
cd $src

# standalone NAME DIR...: a copy of a cached module as its own module, because Go refuses overlays there.
standalone() {
  local to=$work/$1; rm -rf $to; mkdir -p $to
  cp -R $2/. $to/; chmod -R u+w $to
  print -r -- $to
}

part_yaml() {
  local y="$(go list -m -f '{{.Dir}}' gopkg.in/yaml.v3)" m
  m=$(standalone yamlmod $y)
  mkdir -p $work/check; cp $here/go/check.go.txt $work/check/check.go; print 'module gopkg.in/check.v1' > $work/check/go.mod
  print 'module gopkg.in/yaml.v3\ngo 1.22\nrequire gopkg.in/check.v1 v1.0.0\nreplace gopkg.in/check.v1 => ../check' > $m/go.mod
  cp $(shim ffi.go yaml) $m/blood_ffi.go; cp $(shim nodes.go yaml) $m/blood_nodes.go
  cp $(shim yaml_differential_test.go yaml) $m/blood_differential_test.go
  cd $m
  echo "== yaml.v3 against Blood, random documents"
  gorun -run TestDifferentialYAML .
  sed -e 's/func (p \*parser) parse() \*Node {/func (p *parser) parseGo() *Node {/' -e 's/child := p.parse()/child := p.parseGo()/' $y/decode.go > decode.go
  sed -e 's/func (e \*encoder) marshalDoc(/func (e *encoder) marshalDocGo(/' $y/encode.go > encode.go
  rm blood_differential_test.go; cp $(shim yaml_shim.go yaml) $m/blood_shim.go
  echo "== yaml.v3's own tests on Blood's parser and writer"
  gorun .
  cd $src
}

# Go's config types become settings/schema.blood, so the two cannot drift apart unnoticed.
part_schema() {
  local c=$src/internal/config
  overlay=("$c/zz_schema_test.go" $(shim schema_test.go config))
  write_overlay $work/schema.json
  BP_SCHEMA=$work/schema.blood gorun -overlay $work/schema.json -run TestWriteSchema ./internal/config > /dev/null
  if ! cmp -s $work/schema.blood $root/settings/schema.blood; then
    if [[ -n ${BP_UPDATE:-} ]]; then cp $work/schema.blood $root/settings/schema.blood; echo "schema updated"; else echo "settings/schema.blood is stale"; exit 1; fi
  else echo "== settings/schema.blood matches the Go types"; fi
}

# renamed SRC OUT NAME...: a copy of a Go file in which each named function ends in Go instead.
renamed() {
  local from=$1 to=$2 n; shift 2; mkdir -p ${to:h}; cp $from $to; chmod u+w $to
  for n in $@; do
    N=$n perl -pi -e 'my $n=$ENV{N}; my $m=lcfirst($n)."Go"; s/^func (\([^)]*\) )?\Q$n\E\(/"func ".($1||"")."$m("/e' $to
  done
}

SHIMMED=(validateStartupConfig sanitizeStartupConfig SanitizeGeminiKeys SanitizeCodexKeys SanitizeClaudeKeys SanitizeOAuthModelAlias
  SanitizeOAuthSettings SanitizeOAuthRequestScopedErrors SanitizePayloadRules NormalizeOAuthExcludedModels decodeConfigStream
  encodeConfigDocument flattenV8 NormalizeConfigLayoutSilent removeConflictingConfigPaths IsV8ConfigLayout setConfigScalar
  ValidateV8Config renderStartupConfig inspectConfigSecrets NormalizeCollectionNodeStyles NormalizeV8ConfigAliases
  ProjectV8ConfigAliases looksLikeBcrypt hashSecret validateTrustedProxies)

# with_blood_config: puts Blood behind internal/config in the current overlay.
with_blood_config() {
  local c=$src/internal/config f
  overlay+=("$c/blood_ffi.go" $(shim ffi.go config) "$c/blood_nodes.go" $(shim nodes.go config yaml.) "$c/blood_config.go" $(shim config_blood.go config) "$c/blood_shim.go" $(shim config_shim.go config))
  for f in parse config_load config_validation config_normalization config_stream config_v8 config_v8_api config_upload config_yaml trusted_proxies; do
    renamed $c/$f.go $shims/config/orig/$f.go $SHIMMED
    overlay+=("$c/$f.go" $shims/config/orig/$f.go)
  done
  UN=1 perl -pi -e 's/^func \(cfg \*Config\) UnmarshalYAML\(/func (cfg *Config) unmarshalYAMLGo(/' $shims/config/orig/config_v8.go
}

# The originals next to Blood's answers, for comparing the two.
compare_config() {
  local c=$src/internal/config
  overlay=("$c/blood_ffi.go" $(shim ffi.go config) "$c/blood_nodes.go" $(shim nodes.go config yaml.) "$c/blood_config.go" $(shim config_blood.go config) "$c/blood_gen.go" $(shim config_gen.go config) "$c/blood_differential_test.go" $(shim config_differential_test.go config))
  write_overlay $work/config-compare.json
}

part_config() {
  local c=$src/internal/config
  compare_config
  echo "== config files and Go's text rules: Go against Blood, random input"
  gorun -overlay $work/config-compare.json -run 'TestDifferentialConfig|TestDifferentialText' ./internal/config
  overlay=(); with_blood_config
  write_overlay $work/config-tests.json
  echo "== internal/config: Go's own tests on Blood"
  gorun -overlay $work/config-tests.json ./internal/config
}

part_bcrypt() {
  compare_config
  echo "== bcrypt: Go against Blood, random input"
  gorun -overlay $work/config-compare.json -run TestDifferentialBcrypt ./internal/config
  local m=$(standalone cryptomod "$(go list -m -f '{{.Dir}}' golang.org/x/crypto)")
  cp $(shim ffi.go bcrypt) $m/bcrypt/blood_ffi.go; cp $(shim bcrypt_shim.go bcrypt) $m/bcrypt/blood_shim.go
  renamed $m/bcrypt/bcrypt.go $m/bcrypt/bcrypt.go.new bcrypt; mv $m/bcrypt/bcrypt.go.new $m/bcrypt/bcrypt.go
  echo "== golang.org/x/crypto/bcrypt's own tests on Blood"
  cd $m; gorun ./bcrypt; cd $src
}

with_blood_profiles() {
  local c=$src/internal/clientprofiles f
  overlay+=("$c/blood_ffi.go" $(shim ffi.go clientprofiles) "$c/blood_profiles.go" $(shim profiles_blood.go clientprofiles) "$c/blood_shim.go" $(shim profiles_shim.go clientprofiles))
  for f in profiles enforcement; do
    renamed $c/$f.go $shims/clientprofiles/orig/$f.go WithDefaultPolicies WithSavedPolicies Fingerprint ValidRef Validate ValidateRevocations Resolve Binding ValidateBinding
    overlay+=("$c/$f.go" $shims/clientprofiles/orig/$f.go)
  done
}

# access_files: what both the tests and the comparison need in config_access.
access_files() {
  local a=$src/internal/access/config_access
  overlay+=("$a/blood_ffi.go" $(shim ffi.go configaccess) "$a/blood_profiles.go" $(shim profiles_blood.go configaccess) "$a/blood_access.go" $(shim access_blood.go configaccess))
}

with_blood_access() {
  local a=$src/internal/access/config_access
  access_files
  overlay+=("$a/blood_shim.go" $(shim access_shim.go configaccess))
  renamed $a/provider.go $shims/configaccess/orig/provider.go Authenticate; overlay+=("$a/provider.go" $shims/configaccess/orig/provider.go)
  renamed $a/client_profile_owner.go $shims/configaccess/orig/owner.go Bind; overlay+=("$a/client_profile_owner.go" $shims/configaccess/orig/owner.go)
}

part_access() {
  local a=$src/internal/access/config_access
  overlay=(); access_files
  overlay+=("$a/blood_differential_test.go" $(shim access_differential_test.go configaccess))
  write_overlay $work/access-compare.json
  echo "== client profiles and request keys: Go against Blood, random input"
  gorun -overlay $work/access-compare.json -run TestDifferentialAccess ./internal/access/config_access
  overlay=(); with_blood_config; with_blood_profiles; with_blood_access
  write_overlay $work/access-tests.json
  echo "== Go's own access and client profile tests on Blood"
  gorun -overlay $work/access-tests.json ./internal/clientprofiles ./internal/access/... ./sdk/access
  gorun -overlay $work/access-tests.json -run 'ClientProfile|Auth|Access|Credential|Principal|ApiKey|APIKey' ./internal/api
}

# Tests of handler.go's cache internals: they count calls of a Go function put into the cache, or fill
# Go's own cache map. The same rules are tested in settings/management_tests.blood.
GO_ONLY='TestAuthenticateManagementKey_(ReusesVerifiedSecretWithinOneHourTTL|NeverCachesFailuresAndPreservesIPBan|InvalidatesCacheOnSecretChangeAndRemoval|CoalescesConcurrentColdCacheLookups)|TestManagementAuthCache_BoundsEntries'

part_management() {
  local c=$src/internal/config h=$src/internal/api/handlers/management
  overlay=("$c/blood_ffi.go" $(shim ffi.go config) "$c/blood_nodes.go" $(shim nodes.go config yaml.) "$c/blood_config.go" $(shim config_blood.go config) "$c/blood_gen.go" $(shim config_gen.go config))
  overlay+=("$h/blood_ffi.go" $(shim ffi.go management) "$h/blood_management.go" $(shim management_blood.go management) "$h/blood_differential_test.go" $(shim management_differential_test.go management))
  write_overlay $work/management-compare.json
  echo "== edits and the management key: Go against Blood, random input"
  gorun -overlay $work/management-compare.json -run 'TestDifferential' ./internal/api/handlers/management
  overlay=(); with_blood_config; with_blood_profiles; with_blood_access
  overlay+=("$h/blood_ffi.go" $(shim ffi.go management) "$h/blood_management.go" $(shim management_blood.go management) "$h/blood_shim.go" $(shim management_shim.go management))
  renamed $h/config_v8.go $shims/management/orig/config_v8.go ConfigV8; overlay+=("$h/config_v8.go" $shims/management/orig/config_v8.go)
  renamed $h/handler.go $shims/management/orig/handler.go authenticateManagementKey; overlay+=("$h/handler.go" $shims/management/orig/handler.go)
  write_overlay $work/management-tests.json
  echo "== Go's own management API tests on Blood, without: $GO_ONLY"
  gorun -overlay $work/management-tests.json -skip $GO_ONLY ./internal/api/handlers/management ./internal/api/handlers/managementv8
}

for p in $parts; do part_$p; done
(( bad )) && echo "== something failed" || echo "== all as expected"
exit $bad
