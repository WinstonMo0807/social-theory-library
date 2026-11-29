"""Run pinned oMLX with its cluster housekeeping confined to the candidate."""
import functools
import logging
from dataclasses import replace
import os
from pathlib import Path

from omlx.cluster import launch, worker_shim
from omlx.settings import GlobalSettings
from omlx.scheduler import Scheduler


candidate = Path(os.environ['STL_OMLX_CANDIDATE_ROOT']).resolve()
# These upstream startup helpers otherwise ignore --base-path and use ~/.omlx.
# Do not change HOME or patch the installed dependency files.
worker_shim.ensure_cluster_python_shim = functools.partial(
    worker_shim.ensure_cluster_python_shim, home=candidate / 'omlx-home')
launch.reap_orphaned_launches = functools.partial(
    launch.reap_orphaned_launches, state_dir=candidate / 'omlx-state/cluster/runtime')

# The pinned CLI does not expose SchedulerConfig.prefill_step_size. Bound the
# transient activation batch without truncating inputs or changing FP16 KV.
_scheduler_config = GlobalSettings.to_scheduler_config


@functools.wraps(_scheduler_config)
def candidate_scheduler_config(settings):
    return replace(_scheduler_config(settings), prefill_step_size=128)


GlobalSettings.to_scheduler_config = candidate_scheduler_config

# Record the instantiated engine's value, not just the requested setting.
_create_batch_generator = Scheduler._create_batch_generator


@functools.wraps(_create_batch_generator)
def candidate_batch_generator(scheduler, sampling_params):
    batch = _create_batch_generator(scheduler, sampling_params)
    logging.getLogger(__name__).info('Candidate actual prefill: scheduler=%s batch=%s',
        scheduler.config.prefill_step_size, batch.prefill_step_size)
    return batch


Scheduler._create_batch_generator = candidate_batch_generator

from omlx.cli import main
from omlx import server
from structured_output import install as install_json_grammar

install_json_grammar(server)

# The adapter samples resources and cancellation on these existing heartbeats.
# Keep silent/stalled HTTP waits bounded separately from total generation time.
for _name in ('_with_json_keepalive','_with_sse_keepalive'):
    setattr(server, _name, functools.partial(getattr(server, _name), interval=1.0, disconnect_poll=1.0))

if __name__ == '__main__':
    print('Candidate prefill_step_size=128; full context and KV precision unchanged', flush=True)
    raise SystemExit(main())
