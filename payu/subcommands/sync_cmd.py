# coding: utf-8

# Standard Library
import argparse
import os
from pathlib import Path

# Local
from payu import cli
from payu.experiment import Experiment
from payu.laboratory import Laboratory
import payu.subcommands.args as args
from payu.fsops import read_config
from payu.telemetry import record_run
import payu.errors as errors

from ruamel.yaml import YAML
from payu.sync import SYNC_LOG_FILENAME

title = 'sync'
parameters = {'description': 'Sync model output to a remote directory'}

arguments = [args.model, args.config, args.initial, args.laboratory, args.dir_path,
             args.sync_restarts, args.sync_ignore_last, args.dry_run, args.script_template,
             args.sync_action]

def submit_sync(counter, depends_on=None, config=None):
    """ Submit the sync job by calling runcmd.
    Return the job id of the sync job"""
    sync_config = config.get('sync', {})
    try:
        job_id = runcmd(
            init_run=counter,
            sync_restarts = sync_config.get('restarts', False),
            sync_ignore_last = sync_config.get('ignore_last', False),
            depends_on=depends_on,
            )

    except Exception as e:
        raise errors.PayuRuntimeError(f"Failed to submit sync job: {e}")
    return job_id


def show_sync_log(model_type=None, config_path=None, lab_path=None):
    '''
    Print the sync history saved in <destination>/sync_log.yaml.
    '''

    # 1. Load the experiment (same as runcmd does)
    lab = Laboratory(model_type, config_path, lab_path)
    expt = Experiment(lab)

    # 2. Find the destination folder (reuses an existing payu function)
    destination = expt.get_sync_destination()
    if destination is None: 
        raise errors.PayuConfigError("No local sync destination is configured in config.yaml "
                                     "(or it is on a remote machine).")

    # 3. If there is no history file, stop with a message.
    log_path = Path(destination) / SYNC_LOG_FILENAME
    if not log_path.exists():
        raise errors.PayuRuntimeError(f"No syncs have been performed yet; "
                                "no sync history in {destination}.")

    # 4. Read the notes and print each one. 
    notes = YAML().load(log_path) or []
    for note in notes: 
        print(f"{note.get('time')}  run {note.get('run')}  ->  {note.get('destination')}")
        print(f"    copied:  {', '.join(note.get('copied', [])) or 'none'}")
        print(f"    failed:  {', '.join(note.get('failed', [])) or 'none'}")
        print(f"    deleted from scratch:  "
              f"{', '.join(note.get('deleted_from_scratch', [])) or 'none'}")

def runcmd(model_type=None, config_path=None, init_run=None, lab_path=None, dir_path=None, 
           sync_restarts=None, sync_ignore_last=None, dry_run=False, depends_on=None,
           script_template=None, sync_action=None):

    if sync_action == "log":     # did the user type "payu sync log"?
        show_sync_log()     # yes -> show the history
        return              # and stop (no PBS job!)

    # Otherwise place the PBS order as usual. 
    pbs_config = read_config(config_path)

    pbs_vars = cli.set_env_vars(init_run=init_run,
                                lab_path=lab_path,
                                dir_path=dir_path,
                                sync_restarts=sync_restarts,
                                sync_ignore_last=sync_ignore_last,
                                script_template=script_template,
                                )

    sync_config = pbs_config.get('sync', {})

    default_ncpus = 1
    default_queue = 'copyq'
    default_mem = '2GB'
    default_walltime = '10:00:00'

    pbs_config['queue'] = sync_config.get('queue', default_queue)

    pbs_config['ncpus'] = sync_config.get('ncpus', default_ncpus)

    pbs_config['mem'] = sync_config.get('mem', default_mem)

    pbs_config['walltime'] = sync_config.get('walltime', default_walltime)

    sync_jobname = sync_config.get('jobname')
    if not sync_jobname:
        pbs_jobname = pbs_config.get('jobname')
        if not pbs_jobname:
            if dir_path and os.path.isdir(dir_path):
                pbs_jobname = os.path.basename(dir_path)
            else:
                pbs_jobname = os.path.basename(os.getcwd())

        sync_jobname = pbs_jobname[:13] + '_s'

    pbs_config['jobname'] = sync_jobname[:15]

    pbs_config['qsub_flags'] = sync_config.get('qsub_flags', '')

    # Initialise experiment to determine archive path and run number (which is needed to write job file)
    lab = Laboratory(model_type, config_path, lab_path)
    expt = Experiment(lab)

    # Submit the sync job and write queue job file
    job_id = cli.submit_job('payu-sync', pbs_config, pbs_vars, expt=expt, 
                   current_run=init_run, job_type='sync',
                   dry_run=dry_run, depends_on=depends_on)
    return job_id


def runscript(**run_args):
    run_args = argparse.Namespace(**run_args)
    
    pbs_vars = cli.set_env_vars(init_run=run_args.init_run,
                                lab_path=run_args.lab_path,
                                dir_path=run_args.dir_path,
                                sync_restarts=run_args.sync_restarts,
                                sync_ignore_last=run_args.sync_ignore_last)

    for var in pbs_vars:
        os.environ[var] = str(pbs_vars[var])

    lab = Laboratory(run_args.model_type,
                     run_args.config_path,
                     run_args.lab_path)
    expt = Experiment(lab)
    # Set the counters to keep the run number for sync job file
    expt.set_counters(keep_run_number=True)

    try:
        expt.sync()
        sync_status = 0
    except:
        sync_status = 1
        raise
    finally:
        # Record sync job information into job file
        job_file_path = expt.get_job_file(type='sync')

        # Record the sync status (duration time and success/failure) in the job file
        record_run(
            timings=expt.timings,
            scheduler=expt.scheduler,
            status=sync_status,
            config=expt.config,
            file_path=job_file_path,
            archive_path=Path(expt.archive_path),
            type="sync",
            stage="exited"
        )
