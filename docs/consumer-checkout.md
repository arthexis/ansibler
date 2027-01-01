# Locally supplied consumer source (#30)

The direct `./deploy.sh` entrypoint operates on the source files already
present locally. No Git dependency, branch selection, clean checkout,
commit argument, GitHub access, or Watchtower contact is required. This
also supports a local edited tree, an archive without `.git`, or a checkout
produced by Remote. The launcher and release declaration must be usable.

`observe_local_source` checks the executable launcher, decodes the native
release declaration, reads declared hook files as data, and records
digests of the actual observed deployment inputs. It does not execute
them. The scanner's full graph checks, the actual source/artifact receipt,
and runtime service/backup/recovery constraints remain separate; a digest
of selected inputs is not a complete application artifact claim, nor
an independent authorization. The controller owns the stationary source
during the attempt and must observe the actual installed artifact.

The existing schema 1/2 declaration field named `revision` is a logical
migration namespace, not a Git object ID. Git metadata, when independently
available, may appear once as informational receipt metadata; local
changes must not be misrepresented as the unmodified commit. The direct
local installer never fetches, validates branches, or contacts a gateway.
If a distinct Remote operation selects and obtains a remote revision,
that is the responsibility of that upstream operation, not a prerequisite
for running the local launcher.

The generic executor still needs to integrate this read-only observation
into its real admission, durable attempt/receipt and recovery path. The
current disposable launcher is unchanged. No production installation or
additional deployment dispatcher is added by this increment.
