from . import models


def uninstall_hook(env):
    env.cr.execute('DROP TRIGGER IF EXISTS gt_period ON gt_coaching_membership')
    env.cr.execute('DROP FUNCTION IF EXISTS gt_check_period()')
