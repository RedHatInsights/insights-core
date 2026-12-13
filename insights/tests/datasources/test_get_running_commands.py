import os
from unittest.mock import patch

import pytest

from insights.combiners.ps import Ps
from insights.parsers.ps import PsEoCmd
from insights.specs.datasources import get_running_commands
from insights.tests import context_wrap

PS_EO_CMD = """
   PID  PPID NLWP COMMAND
     1     0    1 /usr/lib/systemd/systemd --switched-root --system --deserialize 22
     2     0    1 [kthreadd]
   988     2    1 /usr/sbin/httpd -DFOREGROUND
  1036     2    1 /usr/sbin/httpd -DFOREGROUND
  1037     2    1 /usr/sbin/httpd -DFOREGROUND
  1038     2    1 /usr/sbin/httpd -DFOREGROUND
  1039     2    1 /usr/sbin/httpd -DFOREGROUND
  1040     2    1 /usr/local/sbin/httpd -DFOREGROUND
 28218     2    1 /usr/bin/java TestSleepMethod1
 28219     2    1 java TestSleepMethod1
 28240     2    1 /usr/lib/jvm/java-1.8.0-openjdk-1.8.0.292.b10-1.el7_9.x86_64/jre/bin/java TestSleepMethod2
333083     2    1 /opt/apps/pycharm-2021.1.1/jbr/bin/java -classpath /opt/apps/pycharm-2021.1.1/lib/bootstrap.jar:/opt/apps/pycharm-2021.1.1/lib/util.jar:/opt/apps/pycharm-2021.1.1/lib/jdom.jar:/opt/apps/pycharm-2021.1.1/lib/log4j.jar:/opt/apps/pycharm-2021.1.1/lib/jna.jar -Xms128m -Xmx2048m -XX:ReservedCodeCacheSize=512m -XX:+UseG1GC -XX:SoftRefLRUPolicyMSPerMB=50 -XX:CICompilerCount=2 -XX:+HeapDumpOnOutOfMemoryError -XX:-OmitStackTraceInFastThrow -ea -Dsun.io.useCanonCaches=false -Djdk.http.auth.tunneling.disabledSchemes="" -Djdk.attach.allowAttachSelf=true -Djdk.module.illegalAccess.silent=true -Dkotlinx.coroutines.debug=off -Dsun.tools.attach.tmp.only=true -XX:ErrorFile=/opt/java_error_in_pycharm_%p.log -XX:HeapDumpPath=/opt/java_error_in_pycharm_.hprof -Didea.vendor.name=JetBrains -Didea.paths.selector=PyCharm2021.1 -Djb.vmOptionsFile=/opt/.config/JetBrains/PyCharm2021.1/pycharm64.vmoptions -Didea.platform.prefix=Python com.intellij.idea.Main
"""

PS_EO_CMD_ONE = """
   PID  PPID NLWP COMMAND
     1     0    1 /usr/lib/systemd/systemd --switched-root --system --deserialize 22
     2     0    1 [kthreadd]
   988     2    1 /usr/sbin/httpd -DFOREGROUND
"""

PS_EO_CMD_MISSING = """
PID  PPID NLWP COMMAND
  1     0    1 /usr/lib/systemd/systemd --switched-root --system --deserialize 22
  2     0    1 [kthreadd]
"""

PS_EO_CMD_EXCEPTIONS = """
  PID  PPID NLWP COMMAND
    1     0    1 /usr/lib/systemd/systemd --switched-root --system --deserialize 22
    2     0    1 [kthreadd]
28218     2    1 /usr/bin/java TestSleepMethod1
28219     2    1 /opt/no_such_path/java
28220     2    1 /opt/stat_raises_exception/java
28221     2    1 /opt/resolve_to/stat_raises_exception/java
"""

PS_EO_CMD_NON_SYSTEM_COMMANDS = """
   PID  PPID NLWP COMMAND
     1     0    1 /usr/lib/systemd/systemd --switched-root --system --deserialize 22
     2     0    1 [kthreadd]
   981     2    1 /usr/sbin/httpd
   982     2    1 /home/invalid_parent_owner/httpd
   983     2    1 /opt/invalid_command_owner/httpd
   984     2    1 /opt/invalid_parent_permissions/httpd
   985     2    1 /opt/invalid_command_permissions/httpd
   986     2    1 /opt/symlink_to/invalid_parent_owner/httpd
   987     2    1 /opt/symlink_to/invalid_command_owner/httpd
   988     2    1 /opt/symlink_to/invalid_parent_permissions/httpd
   989     2    1 /opt/symlink_to/invalid_command_permissions/httpd
   990     2    1 /opt/symlink_in_realpath/httpd
"""

PS_EO_CMD_SYMLINK = """
   PID  PPID NLWP COMMAND
     1     0    1 /usr/lib/systemd/systemd --switched-root --system --deserialize 22
     2     0    1 [kthreadd]
   981     2    1 /sbin/httpd
"""

STAT_FILE_VALID = os.stat_result(
    (
        0o100755,  # mode
        None,  # ino
        None,  # dev
        None,  # nlink
        0,  # uid
        1000,  # gid
        1,  # size
        None,  # atime
        None,  # mtime
        None,  # ctime
    )
)

STAT_DIR_VALID = os.stat_result(
    (
        0o040755,  # mode
        None,  # ino
        None,  # dev
        None,  # nlink
        0,  # uid
        1000,  # gid
        1,  # size
        None,  # atime
        None,  # mtime
        None,  # ctime
    )
)

STAT_FILE_SYMLINK = os.stat_result(
    (
        0o120755,  # mode
        None,  # ino
        None,  # dev
        None,  # nlink
        0,  # uid
        1000,  # gid
        1,  # size
        None,  # atime
        None,  # mtime
        None,  # ctime
    )
)

STAT_FILE_INVALID_OWNER = os.stat_result(
    (
        0o100755,  # mode
        None,  # ino
        None,  # dev
        None,  # nlink
        1000,  # uid - invalid
        1000,  # gid
        1,  # size
        None,  # atime
        None,  # mtime
        None,  # ctime
    )
)

STAT_DIR_INVALID_OWNER = os.stat_result(
    (
        0o040755,  # mode
        None,  # ino
        None,  # dev
        None,  # nlink
        1000,  # uid - invalid
        1000,  # gid
        1,  # size
        None,  # atime
        None,  # mtime
        None,  # ctime
    )
)

STAT_FILE_INVALID_PERMISSIONS = os.stat_result(
    (
        0o100775,  # mode - invalid
        None,  # ino
        None,  # dev
        None,  # nlink
        0,  # uid
        1000,  # gid
        1,  # size
        None,  # atime
        None,  # mtime
        None,  # ctime
    )
)


STAT_DIR_INVALID_PERMISSIONS = os.stat_result(
    (
        0o040775,  # mode - invalid
        None,  # ino
        None,  # dev
        None,  # nlink
        0,  # uid
        1000,  # gid
        1,  # size
        None,  # atime
        None,  # mtime
        None,  # ctime
    )
)


def fake_realpath(path):
    symlinks = {
        "/sbin/httpd": "/usr/sbin/httpd",
        "/opt/symlink_to/invalid_parent_owner/httpd": "/home/invalid_parent_owner/httpd",
        "/opt/symlink_to/invalid_command_owner/httpd": "/opt/invalid_command_owner/httpd",
        "/opt/symlink_to/invalid_parent_permissions/httpd": "/opt/invalid_parent_permissions/httpd",
        "/opt/symlink_to/invalid_command_permissions/httpd": "/opt/invalid_command_permissions/httpd",
        "/opt/resolve_to/stat_raises_exception/java": "/opt/stat_raises_exception/java",
    }
    return symlinks[path] if path in symlinks else path


def fake_lstat(path):
    stats = {
        "/opt/invalid_command_owner/httpd": STAT_FILE_INVALID_OWNER,
        "/home/invalid_parent_owner": STAT_DIR_INVALID_OWNER,
        "/opt/invalid_command_permissions/httpd": STAT_FILE_INVALID_PERMISSIONS,
        "/opt/invalid_parent_permissions": STAT_DIR_INVALID_PERMISSIONS,
        "/opt/symlink_in_realpath/httpd": STAT_FILE_SYMLINK,
    }

    if path in stats:
        return stats[path]
    elif path == "/opt/stat_raises_exception/java":
        raise OSError()
    elif os.path.basename(path) in ("systemd", "java", "httpd"):
        return STAT_FILE_VALID
    else:
        return STAT_DIR_VALID


class FakeContext(object):
    def shell_out(self, cmd, split=True, timeout=None, keep_rc=False, env=None, signum=None):
        tmp_cmd = cmd.strip().split()
        if tmp_cmd[-1].startswith('/opt/no_such_path/'):
            raise Exception()
        elif tmp_cmd[-1].startswith('/'):
            return [tmp_cmd[-1], ]
        elif tmp_cmd[-1].endswith('java'):
            return ['/usr/bin/java', ]
        elif tmp_cmd[-1].endswith('httpd'):
            return ['/usr/sbin/httpd', ]

        raise Exception()


@pytest.mark.parametrize(
    "raw_data, cmds, expected_result",
    [
        pytest.param(
            PS_EO_CMD_ONE,
            ["httpd"],
            ['/usr/sbin/httpd'],
            id="one running httpd command found",
        ),
        pytest.param(
            PS_EO_CMD,
            ["httpd"],
            ['/usr/local/sbin/httpd', '/usr/sbin/httpd'],
            id="multiple running httpd commands found",
        ),
        pytest.param(
            PS_EO_CMD,
            ["java"],
            [
                '/opt/apps/pycharm-2021.1.1/jbr/bin/java',
                '/usr/bin/java',
                '/usr/lib/jvm/java-1.8.0-openjdk-1.8.0.292.b10-1.el7_9.x86_64/jre/bin/java',
            ],
            id="multiple running java commands found",
        ),
        pytest.param(
            PS_EO_CMD,
            ['java', 'httpd'],
            [
                '/opt/apps/pycharm-2021.1.1/jbr/bin/java',
                '/usr/bin/java',
                '/usr/lib/jvm/java-1.8.0-openjdk-1.8.0.292.b10-1.el7_9.x86_64/jre/bin/java',
                '/usr/local/sbin/httpd',
                '/usr/sbin/httpd',
            ],
            id="multiple different running commands found",
        ),
        pytest.param(
            PS_EO_CMD_SYMLINK,
            ["httpd"],
            ["/usr/sbin/httpd"],
            id="found real command from symlink",
        ),
        pytest.param(
            PS_EO_CMD_MISSING,
            ['java', 'httpd'],
            [],
            id="no running commands found",
        ),
        pytest.param(
            PS_EO_CMD_EXCEPTIONS,
            ["httpd", "java"],
            ['/usr/bin/java'],
            id="skip unresolvable command paths",
        ),
        pytest.param(
            PS_EO_CMD_NON_SYSTEM_COMMANDS,
            ["httpd"],
            ["/usr/sbin/httpd"],
            id="skip non-system commands",
        )
    ],
)
def test_get_running_commands_present(raw_data, cmds, expected_result):
    pseo = PsEoCmd(context_wrap(raw_data))
    ps = Ps(None, None, None, None, None, pseo)
    assert ps is not None
    ctx = FakeContext()

    with patch('os.path.realpath', fake_realpath):
        with patch('os.lstat', fake_lstat):
            results = get_running_commands(ps, ctx, cmds)

    assert results == expected_result


def test_get_running_commands_exception():
    pseo = PsEoCmd(context_wrap(PS_EO_CMD_MISSING))
    ps = Ps(None, None, None, None, None, pseo)
    assert ps is not None
    ctx = FakeContext()

    with pytest.raises(TypeError):
        get_running_commands(ps, ctx, 'not_a_list')

    with pytest.raises(TypeError):
        get_running_commands(ps, ctx, [])
