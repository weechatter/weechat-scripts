# -*- coding: utf-8 -*-
#
# Copyright (c) 2019-2023 by nils_2 <nils_2@libera.#weechat>
#
# collapse channel buffers from servers without focus
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.
#
# 2019-03-13: nils_2, (freenode.#weechat)
#       0.1 : initial release, py3k-ok
#
# 2019-03-19: nils_2, (freenode.#weechat)
#       0.2 : add function exclude hotlist
#
# 2019-03-19: nils_2, (freenode.#weechat)
#       0.3 : add function activity
#
# 2019-03-21: nils_2, (freenode.#weechat)
#       0.4 : workaround for bug https://github.com/weechat/weechat/issues/1325#event-2214793184
#           : workaround for signal buffer_switch, otherwise the warning "/allchan -current" will be printed
#           : add command help
#           : fix "/allchan -current" warning when /server raw is executed
#
# 2019-03-23: nils_2, (freenode.#weechat)
#       0.5 : fix "/allchan -current" warning when signal "buffer_opened" is called
#           : changed default value for hotlist option
#
# 2019-05-09: nils_2, (freenode.#weechat)
#       0.6 : fix hiding of channel buffer when private buffer opens
#
# 2019-09-06: nils_2, (freenode.#weechat)
#       0.7 : fix: ignore "slack" for signal "buffer_switch"
#
# 2020-07-20: Sébastien Helleu
#       0.8 : fix: add missing "/" in /allchan command
#
# 2021-11-06: Sébastien Helleu
#       0.9 : make script compatible with WeeChat >= 3.4
#             (new parameters in function hdata_search)
#
# 2023-09-01: nils_2, (libera.#weechat)
#       1.0 : check for buffer_ptr and for irc buffer
#
# 2023-09-02: nils_2, (libera.#weechat)
#       1.1 : one more check for buffer_ptr
#
# 2023-09-08: nils_2, (libera.#weechat)
#       1.2 : when in non-irc buffers (eg. /server raw) exclude channels are ignored, internal changes
#
# 2024-11-16: nils_2, (libera.#weechat)
#       1.3 : hook_signal(hotlist_changed) fixed.
#
# 2026-09-20: local patch
#       1.4 : fix: parted channels stayed hidden forever ("-parted" added to every unhide)
#           : fix: "/wait 1ms /mute" did not delay anything, replaced by a real hook_timer,
#             so localvar_server of a freshly joined buffer is available
#           : fix: buffer_opened/closed used an inverted "if not signal_data" branch
#           : fix: server *name* was passed where a buffer *pointer* was expected (startup, toggle_refresh)
#           : fix: exclude_hotlist() used buffer_number, now uses buffer_pointer
#           : fix: empty "-exclude=" argument is no longer passed to /allchan
#           : fix: infolist_free() was skipped when infolist_get() returned nothing

# idea and testing by DJ-ArcAngel

try:
    import weechat, re

except Exception:
    print("This script must be run under WeeChat.")
    print("Get WeeChat now at: https://weechat.org/")
    quit()

SCRIPT_NAME     = "collapse_channel"
SCRIPT_AUTHOR   = "nils_2 <weechatter@arcor.de>"
SCRIPT_VERSION  = "1.4"
SCRIPT_LICENSE  = "GPL"
SCRIPT_DESC     = "collapse channel buffers from servers without focus"

OPTIONS         = { 'server_exclude'        : ('','exclude some server, comma separated list (wildcard "*" is allowed)'),
                    'channel_exclude'       : ('','exclude some channel, comma separated list. This is server independent (wildcard "*" is allowed)'),
                    'single_channel_exclude': ('','exclude specific channels on specific server, space separated list (eg. freenode.#weechat)'),
                    'hotlist'               : ('4','unhide buffer by activity, when buffer is added to hotlist (0=off, 1=message, 2=private message, 3=highlight, 4=all)'),
                    'activity'              : ('off','show channels with activity only (see option hotlist). all exclude options will be ignored'),
                  }

version = 0

# ================================[ helpers ]===============================
def activity_off():
    """True when option 'activity' is disabled."""
    return OPTIONS['activity'].lower() in ('no', 'off', '0', 'false')


def allchan_hide_with_exclude():
    """Hide all channels, honouring option channel_exclude.

    An empty '-exclude=' argument is not passed on: depending on the WeeChat
    version it is either ignored or treated as an empty channel name.
    """
    if OPTIONS['channel_exclude']:
        weechat.command('', '/allchan -exclude=%s /buffer hide' % OPTIONS['channel_exclude'])
    else:
        weechat.command('', '/allchan /buffer hide')


def allchan_hide_all():
    weechat.command('', '/allchan /buffer hide')


def allchan_unhide_current(buffer_ptr):
    """Unhide every channel of the server the given buffer belongs to.

    '-parted' is essential here: channels you left are skipped by /allchan by
    default, so without it they would stay hidden forever once collapsed.
    """
    if not buffer_ptr:
        return
    weechat.command(buffer_ptr, '/allchan -current -parted /buffer unhide')


def allchan_unhide_all():
    weechat.command('', '/allchan -parted /buffer unhide')


def server_buffer(server):
    """Return the pointer of the server buffer, or '' if there is none."""
    if not server:
        return ''
    return weechat.buffer_search('irc', 'server.%s' % server)


def buffer_server(buffer_ptr):
    """Internal server name of a buffer ('' if it has none)."""
    if not buffer_ptr:
        return ''
    return weechat.buffer_get_string(buffer_ptr, 'localvar_server')

# ================================[ buffer open/closed ]===============================
def buffer_opened_closed_cb(data, signal, signal_data):
    global OPTIONS

    # localvar_server is not set yet when the buffer opens, so read the plain
    # name from the infolist and derive the server from it as a fallback.
    infolist = weechat.infolist_get('buffer', signal_data, '')
    if not infolist:
        return weechat.WEECHAT_RC_OK
    plugin_name = ''
    name = ''
    if weechat.infolist_next(infolist):
        plugin_name = weechat.infolist_string(infolist, 'plugin_name')
        name = weechat.infolist_string(infolist, 'name')
    weechat.infolist_free(infolist)

    # TODO how about matrix script or other non-irc channel buffer? no idea! help is welcome
    if plugin_name != "irc":                                            # for example /fset, /color etc.pp buffer
        return weechat.WEECHAT_RC_OK

    if not activity_off():
        allchan_hide_all()
        exclude_hotlist()
        return weechat.WEECHAT_RC_OK

    allchan_hide_with_exclude()

    # Prefer the localvar (set on buffer_closed and on already known buffers),
    # fall back to the part before the first "." of the buffer name.
    server = buffer_server(signal_data)
    if not server and name.find('.') != -1:
        server = name.split('.', 1)[0]

    buffer_ptr = server_buffer(server)
    if buffer_ptr:
        allchan_unhide_current(buffer_ptr)
        allchan_hide_with_exclude()
    else:
        # no usable server buffer (eg. irc_raw): fall back to the current buffer
        allchan_unhide_current(weechat.current_buffer())

    exclude_server()
    single_channel_exclude()
    exclude_hotlist()
    return weechat.WEECHAT_RC_OK

# ============================[ buffer_switch ]===========================
def buffer_switch_cb(data, signal, signal_data):
    """Defer the real work by one millisecond.

    When irc.look.buffer_switch_join is ON, localvar_server of the buffer you
    just joined is not set yet while this signal runs. The old
    '/wait 1ms /mute' did not delay anything - it ran an empty /mute after 1ms
    while the code below continued immediately.

    The full_name is passed to the timer instead of the raw pointer, so a
    buffer that was closed in the meantime cannot be dereferenced.
    """
    if not signal_data:
        return weechat.WEECHAT_RC_OK
    full_name = weechat.buffer_get_string(signal_data, 'full_name')
    if not full_name:
        return weechat.WEECHAT_RC_OK
    weechat.hook_timer(1, 0, 1, 'buffer_switch_timer_cb', full_name)
    return weechat.WEECHAT_RC_OK


def buffer_switch_timer_cb(full_name, remaining_calls):
    buffer_ptr = weechat.buffer_search('==', full_name)
    if buffer_ptr:
        do_buffer_switch(buffer_ptr)
    return weechat.WEECHAT_RC_OK


def do_buffer_switch(buffer_ptr):
    global OPTIONS, version

    plugin_name = weechat.buffer_get_string(buffer_ptr, 'localvar_plugin')
    if plugin_name != "irc":                                            # script only supports irc plugin!
        return weechat.WEECHAT_RC_OK

    server = buffer_server(buffer_ptr)
    server_ptr = server_buffer(server)
    if not server_ptr and server != 'irc_raw':                          # buffer pointer exists?
        return weechat.WEECHAT_RC_OK                                    # no!

    if activity_off():
        allchan_hide_with_exclude()
        if server == 'irc_raw':                                         # buffer is /server raw
            allchan_unhide_all()
            allchan_hide_with_exclude()
        elif server != '':                                              # a buffer with server
            allchan_unhide_current(server_ptr)
        exclude_server()
        single_channel_exclude()
    else:
        if int(version) <= 0x02040000:                                  # workaround
            weechat.command(buffer_ptr, '/allchan -current -parted /buffer hide')
        bufpointer = weechat.window_get_pointer(weechat.current_window(), 'buffer')
        allchan_hide_all()
        if bufpointer:
            weechat.command(bufpointer, '/buffer unhide')               # unhide current channel
    exclude_hotlist()
    return weechat.WEECHAT_RC_OK

# ================================[ hotlist changed ]==============================
def hotlist_changed_cb(data, signal, signal_data):
    if activity_off():
        exclude_server()
        single_channel_exclude()
    exclude_hotlist()
    return weechat.WEECHAT_RC_OK

# ================================[ window switch ]===============================
def window_switch_cb(data, signal, signal_data):
    bufpointer = weechat.window_get_pointer(signal_data, 'buffer')
    if bufpointer:
        buffer_switch_cb(data, signal, bufpointer)
    return weechat.WEECHAT_RC_OK

# ================================[ server signals ]===============================
def irc_server_disconnected_cb(data, signal, signal_data):
    refresh_from_current_buffer()
    return weechat.WEECHAT_RC_OK


def irc_server_connected_cb(data, signal, signal_data):
    refresh_from_current_buffer()
    return weechat.WEECHAT_RC_OK


def refresh_from_current_buffer():
    """Re-apply the collapse state based on the buffer the user is looking at.

    The server signals deliver a server *name*, not a buffer pointer, so the
    current buffer is the only reliable starting point here.
    """
    buffer_ptr = weechat.current_buffer()
    if buffer_ptr:
        do_buffer_switch(buffer_ptr)

# ================================[ excludes ]===============================
def exclude_hotlist():
    if OPTIONS['hotlist'] == '0' or OPTIONS['hotlist'] == '':
        return weechat.WEECHAT_RC_OK
    try:
        wanted = int(OPTIONS['hotlist'])
    except ValueError:
        return weechat.WEECHAT_RC_OK

    infolist = weechat.infolist_get('hotlist', '', '')
    if not infolist:
        return weechat.WEECHAT_RC_OK
    while weechat.infolist_next(infolist):
        # buffer_number is unreliable: merged buffers share a number and the
        # numbering shifts while buffers are hidden. Use the pointer instead.
        buffer_ptr = weechat.infolist_pointer(infolist, 'buffer_pointer')
        priority = weechat.infolist_integer(infolist, 'priority')
        if buffer_ptr and (wanted == priority or wanted == 4):
            weechat.command(buffer_ptr, '/buffer unhide')
    weechat.infolist_free(infolist)
    return weechat.WEECHAT_RC_OK


def exclude_server():
    global OPTIONS, version
    if not OPTIONS['server_exclude']:
        return

    for server_exclude in OPTIONS['server_exclude'].split(','):
        server_exclude = server_exclude.strip()
        if not server_exclude:
            continue
        if server_exclude == '*':                                       # show buffer for all server
            weechat.command('', '/buffer unhide -all')                  # simply unload script, no!? :-)
            break

        # search exclude server in list of servers
        hdata = weechat.hdata_get('irc_server')
        servers = weechat.hdata_get_list(hdata, 'irc_servers')
        if int(version) >= 0x03040000:
            server = weechat.hdata_search(
                hdata,
                servers,
                '${irc_server.name} =* ${server_name}',
                {},
                {'server_name': server_exclude},
                {},
                1,
            )
        else:
            server = weechat.hdata_search(
                hdata,
                servers,
                '${irc_server.name} =* %s' % server_exclude,
                1,
            )
        if server:
            buffer_ptr = weechat.hdata_pointer(hdata, server, 'buffer')
            if buffer_ptr:                                              # buffer pointer exists?
                allchan_unhide_current(buffer_ptr)                      # yes!
    return


def single_channel_exclude():
    if OPTIONS['single_channel_exclude']:
        # space separated list for /buffer unhide
        weechat.command('', '/buffer unhide %s' % OPTIONS['single_channel_exclude'])
    return

# ================================[ weechat options & description ]===============================
def init_options():
    for option, value in list(OPTIONS.items()):
        weechat.config_set_desc_plugin(option, '%s (default: "%s")' % (value[1], value[0]))
        if not weechat.config_is_set_plugin(option):
            weechat.config_set_plugin(option, value[0])
            OPTIONS[option] = value[0]
        else:
            OPTIONS[option] = weechat.config_get_plugin(option)


def toggle_refresh(pointer, name, value):
    global OPTIONS
    option = name[len('plugins.var.python.' + SCRIPT_NAME + '.'):]      # get optionname
    OPTIONS[option] = value                                             # save new value

    # The old code passed a server buffer pointer that was often empty, which
    # silently skipped the refresh. Use the current buffer instead.
    refresh_from_current_buffer()
    return weechat.WEECHAT_RC_OK


# unhide all buffers when script unloads
def shutdown_cb():
    weechat.command('', '/buffer unhide -all')
    return weechat.WEECHAT_RC_OK

# ================================[ main ]===============================
if __name__ == "__main__":
    if weechat.register(SCRIPT_NAME, SCRIPT_AUTHOR, SCRIPT_VERSION, SCRIPT_LICENSE, SCRIPT_DESC, 'shutdown_cb', ''):
        weechat.hook_command(SCRIPT_NAME, SCRIPT_DESC,
                    '',
                    "Note: channels from disconnected server will be displayed and won't hidden automatically.\n"
                    '- This script only affects channels from irc plugin.\n'
                    '- Use the /fset plugin to configure script: /fset collapse_channel',
                    '',
                    '',
                    '')

        version = weechat.info_get('version_number', '') or 0
        init_options()
        weechat.hook_config('plugins.var.python.' + SCRIPT_NAME + '.*', 'toggle_refresh', '')

        if activity_off():
            # hide all channels
            allchan_hide_with_exclude()
            # show channels of the current server
            # (the old code passed the server *name* where a buffer pointer
            #  was expected, so this unhide went nowhere)
            server_ptr = server_buffer(buffer_server(weechat.current_buffer()))
            if server_ptr:
                allchan_unhide_current(server_ptr)
            exclude_server()
            single_channel_exclude()
        else:
            allchan_hide_all()
        exclude_hotlist()

        weechat.hook_signal('buffer_switch', 'buffer_switch_cb', '')
        weechat.hook_signal('buffer_opened', 'buffer_opened_closed_cb', '')
        weechat.hook_signal('buffer_closed', 'buffer_opened_closed_cb', '')
        weechat.hook_signal('window_switch', 'window_switch_cb', '')
        weechat.hook_signal('irc_server_connected', 'irc_server_connected_cb', '')
        weechat.hook_signal('irc_server_disconnected', 'irc_server_disconnected_cb', '')
        weechat.hook_signal('hotlist_changed', 'hotlist_changed_cb', '')
