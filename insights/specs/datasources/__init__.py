"""
Custom datasources provide functionality beyond ``simple_file`` and ``simple_command``
type datasources.  If the custom datasource is short and concise it may be added to
this module.  Other datasources should be added as a separate module.
Normally custom datasources are necessary for core-collection.  In order for a custom
datasource to execute, all of its dependencies must be explicitly loaded by the client.
The client uses the YAML template :py:data:`insights.collect.default_manifest` and each
parser/combiner/component required by a custom datasource must be included in the YAML
template to ensure it is loaded.
"""

import os
import re
import stat
import time

DEFAULT_SHELL_TIMEOUT = 10
""" int: Default timeout in seconds for ctx.shell_out() commands, must be provided as an arg """

_SAFE_USERNAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
""" Pattern: allow-list of characters permitted in a username used in a command. """

_SYSTEM_COMMAND_OWNER = 0

_SYSTEM_COMMAND_UMASK = stat.S_IWGRP | stat.S_IWOTH  # 0o022


def is_safe_username(name):
    """
    Return whether ``name`` is safe to interpolate into a command run as root.

    Datasources that discover usernames (e.g. from ``pwd.getpwall()`` or ``ps``
    output) may feed them into commands such as ``runuser -l <name> -c '...'``.
    Those commands are executed without a shell, but a crafted username can still
    forge extra ``argv`` tokens once the command string is split (for example a
    name like ``root -c payload`` would inject an attacker-controlled ``-c``).
    To prevent this argument injection an allow-list is applied: the username may
    only contain letters, digits, ``_``, ``.`` and ``-``, and must not start with
    ``-`` (which would be parsed as an option).

    Arguments:
        name (str): The username to validate.

    Returns:
        bool: ``True`` if the username is safe to use in a command.
    """
    return bool(name) and bool(_SAFE_USERNAME.fullmatch(name))


def _get_path_chain(path):
    """
    Return all parent paths of a path and the path itself, from the root path on.
    """
    chain = [path]
    current = path
    parent = os.path.dirname(current)
    while current != parent:
        chain.append(parent)
        current = parent
        parent = os.path.dirname(current)

    return reversed(chain)


def _get_system_command_path(ctx, cmd):
    """Get a real system command path for a command name or path.

    For a command name or path, return the real path of the corresponding system command if one
    exists, or ``None`` otherwise. A system command is considered one whose real path and all its
    parents are owned by UID 0 (root) and not writable by group and others.
    """
    try:
        cmd_prefix = cmd.split(None, 1)[0]
        output_lines = ctx.shell_out(
            "/usr/bin/which {0}".format(cmd_prefix), timeout=DEFAULT_SHELL_TIMEOUT
        )
        absolute_path = output_lines[0] if output_lines else None

        # os.path.realpath() does not support the 'strict' parameter in old Python versions
        real_path = os.path.realpath(absolute_path)

        # real_path may be invalid or still contain symlinks if the file system changed in the
        # meantime; skip such paths; only root can cause an unsafe path to pass the next checks
        chain = _get_path_chain(real_path)
        for path in chain:
            st = os.lstat(path)
            if (
                stat.S_ISLNK(st.st_mode) or
                st.st_uid != _SYSTEM_COMMAND_OWNER or
                st.st_mode & _SYSTEM_COMMAND_UMASK
            ):
                return None
    except Exception:
        # FIXME: this makes troubleshooting really difficult
        return None

    return real_path


def get_running_commands(ps, ctx, commands):
    """
    Search for a list of commands in Ps combiner output and returns the real path to the command.
    Only system commands are returned. A system command is one whose real path and all its parent
    directories are owned by root and not writable by group and others.

    Arguments:
        ps: Ps combiner object
        ctx: Context of the current collection
        commands(list): List of commands to search for in ps output

    Returns:
        list: List of the real command paths of all the ``commands``.

    Raises:
        TypeError: Raised when ``commands`` args is not a list
    """
    if not commands or not isinstance(commands, list):
        raise TypeError('Commands argument must be a list object and contain at least one item')

    ps_list = [ps.search(COMMAND_NAME__contains=c) for c in commands]
    if ps_list and isinstance(ps_list[0], list):
        ps_cmds = [i for sub_l in ps_list for i in sub_l]
    else:
        ps_cmds = ps_list

    ret = set()
    for cmd in set(p['COMMAND'] for p in ps_cmds):
        real_path = _get_system_command_path(ctx, cmd)
        if real_path:
            ret.add(real_path)
    return sorted(ret)


def get_recent_files(target_path, last_modify_hours=24, latest_count=0):
    """
    Get the recent updated or created files, limited to lastest_count files.

    Symbolic links and hard links are omitted. A file with more than one
    name (``st_nlink > 1``) is a hard link. ``target_path`` itself is rejected
    when it is a symbolic link or not a directory.

    Arguments:
        target_path (string): target path to search
        last_modify_hours (int): specify the recent hours
        latest_count (int): specify the lastest files count with a positive integer

    Returns:
        list: files that updated or creates just in last_modify_hours hours
    """
    latest_files = {}
    try:
        root_st = os.lstat(target_path)
    except OSError:
        return []
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        return []
    current_time = time.time()
    for parent_path, dirnames, report_files in os.walk(target_path, followlinks=False):
        for one_file in report_files:
            t_full_file = os.path.join(parent_path, one_file)
            try:
                st = os.lstat(t_full_file)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or st.st_nlink > 1:
                continue
            if (current_time - st.st_mtime) // 3600 < last_modify_hours:
                latest_files[t_full_file] = st.st_mtime
    result_files = sorted(latest_files, key=lambda x: latest_files[x], reverse=True)
    return result_files[:latest_count] if latest_count > 0 else result_files
