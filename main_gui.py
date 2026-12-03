#!/usr/bin/env python
# -*- coding: utf-8 -*-
# Python version: 3.9.13 64-Bit
# WxPython: v4.1.1
#
# Autor: Leonhard Axtner (d00mfish) 2022
# Developed with VSCode using following Plugins:
#   Python, Pylance, GitLens, German language pack,Python Docstring Generator
#
# TODO:
# - Other output (Midi clock?)
# - Darkmode?

# Imports:
import sys
from os import remove, system
from pathlib import Path
from shutil import copyfile
from subprocess import call
from platform import system
from time import time, monotonic
from threading import Thread, Event, Lock

# local
from sevensegment import SevenSegmentDisp
import bar_clock
import tempo_lock
import beatfinder
import keystroke
import osc_client

import configparser
import pyaudio


import wx
import wx.lib.masked.ipaddrctrl as ipctrl
import wx.lib.agw.peakmeter as PM
import wx.lib.buttons as buttons


IS_MAC = sys.platform == "darwin"

# SYNC button colours on macOS (native buttons ignore colours there)
SYNC_ON_COLOUR = wx.Colour(0, 140, 0)
SYNC_OFF_COLOUR = wx.Colour(200, 0, 0)
# START/STOP while running, deliberately not red (red = sync off)
RUNNING_COLOUR = wx.Colour(0, 95, 180)

# bar trigger: phrase lengths offered in the settings, custom lengths up to BARS_MAX
BAR_PRESETS = (4, 8, 16, 32, 64)
# BAR TRIGGER ON: bright amber with black text, unlike any other button state
# (green / red = sync on / off, blue = running)
BAR_TRIGGER_ON_COLOUR = wx.Colour(255, 170, 0)
# tempo lock indicator: teal = locked, violet = a different tempo is being held back
TEMPO_LOCKED_COLOUR = wx.Colour(0, 128, 128)
TEMPO_HOLDING_COLOUR = wx.Colour(125, 60, 200)
BARS_MAX = 256


def button_face_colour():
    """Face colour for self drawn buttons, a bit lighter (dark mode) or darker than the window"""
    dark = wx.SystemSettings.GetAppearance().IsDark()
    return wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW).ChangeLightness(125 if dark else 90)


class _CentredLabelMixin:
    """Draws (multi-line) labels centred, GenButton only centres a single line"""

    def DrawLabel(self, dc, width, height, dx=0, dy=0):
        dc.SetFont(self.GetFont())
        if self.IsEnabled():
            dc.SetTextForeground(self.GetForegroundColour())
        else:
            dc.SetTextForeground(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
        if not self.up:
            dx = dy = self.labelDelta
        dc.DrawLabel(self.GetLabel(), wx.Rect(dx, dy, width, height), wx.ALIGN_CENTER)


class FlatButton(_CentredLabelMixin, buttons.GenButton):
    """Self drawn button that stretches to fill its sizer cell (used on macOS)"""

    def __init__(self, parent, label):
        super().__init__(parent, wx.ID_ANY, label)
        self.SetBezelWidth(1)
        self.SetUseFocusIndicator(False)


class FlatToggleButton(_CentredLabelMixin, buttons.GenToggleButton):
    """Self drawn toggle button that honours colours and stretches (used on macOS)"""

    def __init__(self, parent, label):
        super().__init__(parent, wx.ID_ANY, label)
        self.SetBezelWidth(1)
        self.SetUseFocusIndicator(False)


def accessibility_app_name(short=False) -> str:
    """The app that needs the Accessibility permission to send key presses"""
    if getattr(sys, "frozen", False):
        return "BPM Sync"
    if short:
        return "your terminal / VS Code"
    return "the app you started BPM Sync from (Terminal, VS Code, ...)"


def open_accessibility_settings(event=None):
    """Adds this app to the Accessibility list (macOS shows its own prompt once) and opens it"""
    keystroke.request_trust()
    keystroke.open_accessibility_settings()


def section_heading(parent, label: str) -> wx.StaticText:
    heading = wx.StaticText(parent, label=label)
    heading.SetFont(heading.GetFont().Bold().Scaled(1.15))
    return heading


class SettingsDialog(wx.Dialog):
    """Settings: the bar trigger (on/off, bars, key, test press) and the tempo lock"""

    def __init__(self, parent, enabled: bool, bars: int, key: str,
                 lock_enabled: bool, max_jump: int, hold_seconds: int):
        super().__init__(parent, title="Settings")
        self.test_timer = None  # wx.CallLater of a running test countdown

        outer = wx.BoxSizer(wx.VERTICAL)

        # BAR TRIGGER
        self.heading_bar_trigger = section_heading(self, "Bar trigger")
        outer.Add(self.heading_bar_trigger, 0, wx.LEFT | wx.RIGHT | wx.TOP, 15)
        self.check_enabled = wx.CheckBox(self, label="Press a key every N bars")
        self.check_enabled.SetValue(enabled)
        outer.Add(self.check_enabled, 0, wx.ALL, 15)

        grid = wx.FlexGridSizer(cols=2, vgap=10, hgap=10)
        grid.AddGrowableCol(1)

        # bars: presets plus a custom number
        grid.Add(wx.StaticText(self, label="Bars"), 0, wx.ALIGN_CENTER_VERTICAL)
        bars_row = wx.BoxSizer(wx.HORIZONTAL)
        self.choice_bars = wx.Choice(self, choices=[str(b) for b in BAR_PRESETS] + ["Custom"])
        self.spin_bars = wx.SpinCtrl(self, min=1, max=BARS_MAX, initial=bars)
        self.choice_bars.SetSelection(BAR_PRESETS.index(bars) if bars in BAR_PRESETS else len(BAR_PRESETS))
        self.choice_bars.Bind(wx.EVT_CHOICE, self.on_choice_bars)
        self.choice_bars.SetMinSize(wx.Size(self.choice_bars.GetTextExtent('Custom').width + 60, -1))
        bars_row.Add(self.choice_bars, 0, wx.RIGHT, 10)
        bars_row.Add(self.spin_bars, 0)
        grid.Add(bars_row, 0)
        self.on_choice_bars(None)

        # key
        grid.Add(wx.StaticText(self, label="Key"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.key_names = keystroke.KEY_NAMES
        self.choice_key = wx.Choice(self, choices=[k.upper() if len(k) == 1 else k.capitalize()
                                                   for k in self.key_names])
        self.choice_key.SetSelection(self.key_names.index(key))
        grid.Add(self.choice_key, 0)
        outer.Add(grid, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 15)

        info = wx.StaticText(self, label=(
            "The key goes to the app that has keyboard focus, on the downbeat after N bars.\n"
            "Bars count from START and RESYNC BAR, at the tempo sent to Resolume.\n"
            "Only while running and switched on."))
        info.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
        outer.Add(info, 0, wx.ALL, 15)

        # Accessibility permission, without it macOS drops the key presses silently
        self.text_permission = wx.StaticText(self, label='')
        self.text_permission.SetFont(self.text_permission.GetFont().Bold())
        outer.Add(self.text_permission, 0, wx.LEFT | wx.RIGHT, 15)
        self.button_permission = wx.Button(self, label='Open Accessibility Settings')
        self.button_permission.Bind(wx.EVT_BUTTON, open_accessibility_settings)
        outer.Add(self.button_permission, 0, wx.LEFT | wx.RIGHT | wx.TOP, 15)
        outer.AddSpacer(15)
        self.Bind(wx.EVT_ACTIVATE, self.on_activate)  # back from System Settings

        # test press after a countdown, to switch to Resolume meanwhile
        self.button_test = wx.Button(self, label="Test key (in 3 s)")
        self.button_test.Bind(wx.EVT_BUTTON, self.on_button_test)
        outer.Add(self.button_test, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 15)
        self.bar_trigger_controls = [self.check_enabled, self.choice_bars, self.spin_bars, self.choice_key,
                                     self.button_permission, self.button_test]

        # TEMPO LOCK
        outer.Add(wx.StaticLine(self), 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 15)
        outer.Add(section_heading(self, "Tempo lock"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 15)
        self.check_lock = wx.CheckBox(self, label="Hold false tempo readings back while sync is on")
        self.check_lock.SetValue(lock_enabled)
        outer.Add(self.check_lock, 0, wx.ALL, 15)
        lock_grid = wx.FlexGridSizer(cols=2, vgap=10, hgap=10)
        lock_grid.Add(wx.StaticText(self, label="Max jump (BPM)"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.spin_max_jump = wx.SpinCtrl(self, min=1, max=50, initial=max_jump)
        lock_grid.Add(self.spin_max_jump, 0)
        lock_grid.Add(wx.StaticText(self, label="Accept a new tempo after (s)"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.spin_hold = wx.SpinCtrl(self, min=5, max=120, initial=hold_seconds)
        lock_grid.Add(self.spin_hold, 0)
        outer.Add(lock_grid, 0, wx.LEFT | wx.RIGHT, 15)
        lock_info = wx.StaticText(self, label=(
            "Readings further than the max jump from the locked tempo are held back; a new tempo "
            "that stays stable this long is accepted, or at once when you click the lock indicator."))
        lock_info.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
        lock_info.Wrap(info.GetBestSize().width)
        outer.Add(lock_info, 0, wx.ALL, 15)
        self.check_lock.Bind(wx.EVT_CHECKBOX, self.on_check_lock)
        self.on_check_lock(None)

        outer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 15)
        self.SetSizer(outer)
        self.update_permission()
        self.CentreOnParent()

    def on_activate(self, event):
        event.Skip()
        if event.GetActive():
            self.update_permission()

    def update_permission(self):
        if not self:
            return
        parent = self.GetParent()
        if keystroke.is_trusted():
            self.text_permission.SetLabel("✓ Accessibility permission granted")
            self.text_permission.SetForegroundColour(parent.status_ok)
            self.button_permission.Hide()
        else:
            self.text_permission.SetLabel(
                "✗ No Accessibility permission: macOS blocks the key presses.\n"
                f"Allow {accessibility_app_name()} under\n"
                "System Settings → Privacy && Security → Accessibility.")
            self.text_permission.SetForegroundColour(parent.status_error)
            self.button_permission.Show()
        self.Fit()

    def on_check_lock(self, event):
        self.spin_max_jump.Enable(self.check_lock.GetValue())
        self.spin_hold.Enable(self.check_lock.GetValue())

    def lock_values(self):
        """(enabled, max_jump, hold_seconds)"""
        return self.check_lock.GetValue(), self.spin_max_jump.GetValue(), self.spin_hold.GetValue()

    def disable_bar_trigger(self):
        """Outside macOS: the tempo lock works, key presses don't"""
        for control in self.bar_trigger_controls:
            control.Disable()
        self.heading_bar_trigger.SetLabel("Bar trigger (macOS only)")

    def on_choice_bars(self, event):
        custom = self.choice_bars.GetSelection() == len(BAR_PRESETS)
        self.spin_bars.Enable(custom)
        if not custom:
            self.spin_bars.SetValue(BAR_PRESETS[self.choice_bars.GetSelection()])

    def selected_key(self) -> str:
        return self.key_names[self.choice_key.GetSelection()]

    def values(self):
        """(enabled, bars, key)"""
        return self.check_enabled.GetValue(), self.spin_bars.GetValue(), self.selected_key()

    def on_button_test(self, event):
        self.button_test.Disable()
        self.test_countdown(3)

    def test_countdown(self, seconds: int):
        if not self:  # dialog closed meanwhile
            return
        if seconds > 0:
            self.button_test.SetLabel(f"Sending in {seconds}…")
            self.test_timer = wx.CallLater(1000, self.test_countdown, seconds - 1)
            return
        self.test_timer = None
        key = self.selected_key()
        if keystroke.is_trusted():
            keystroke.press(key)
            self.button_test.SetLabel(f"Sent {key.upper()}")
        else:
            self.button_test.SetLabel("Blocked: no Accessibility permission")
        self.test_timer = wx.CallLater(2000, self.test_done)

    def test_done(self):
        if not self:
            return
        self.test_timer = None
        self.button_test.SetLabel("Test key (in 3 s)")
        self.button_test.Enable()

    def cancel_test(self):
        """Call before Destroy(), a pending countdown must not press the key later"""
        if self.test_timer is not None:
            self.test_timer.Stop()
            self.test_timer = None


class Main_Frame(wx.Frame):
    '''Frame Class
    '''
    sel_msg_frame = None
    sel_bus_frame = None
    if sys.platform == "darwin":
        CONF_PATH = Path(Path.home(), "Library/Application Support/BPMSync/lastsession.ini")
        OLD_CONF_PATH = Path(Path.home(), "Library/Application Support/BPMtoOSC/lastsession.ini")
    else:
        CONF_PATH = Path(Path.home(), "AppData/Roaming/BPMSync/lastsession.ini")
        OLD_CONF_PATH = Path(Path.home(), "AppData/Roaming/BPMtoOSC/lastsession.ini")
    #CONF_PATH = Path("lastsession.ini")

    def __init__(self, parent=None):
        """Initialize Config Window
            - Reads config file and sets variables
            - Initializes GUI
        """
        # wx.Frame init
        style_dep = wx.DEFAULT_FRAME_STYLE ^ wx.MAXIMIZE_BOX  # ^ wx.RESIZE_BORDER
        super(Main_Frame, self).__init__(parent, title="BPM Sync", style=style_dep)

        # Config Setup
        self.config = configparser.ConfigParser()

        # Manage close event
        wx.CloseEvent.SetCanVeto(wx.CloseEvent(), False)

        # Audio Setup
        self.audio = pyaudio.PyAudio()
        self.input_devices = list()  # pyaudio device index for every combobox entry

        # OSC Setup
        self.osc_client = None

        # BPM Setup
        self.beatfinder = None  # audio analysis instance
        self.send_bpm = 128  # sent bpm when sync is diasabled (used to hold last live or tap value)
        self.beat_divider = 1  # divides beat to get 1/2, 1/4
        self.no_sync_send_thread = Thread(target=self.send_thread_when_no_sync, daemon=True)

        self.bpm_thread_wait_and_terminate = Event()  # c based event to wait in thread or terminate
        self.bpm_thread_wait_and_terminate.clear()

        self.last_tap = list()  # list of taps to determine bpm
        self.buttons_to_disable = list()  # list of buttons to disableon start/stop
        self.flat_buttons = list()  # self drawn buttons (macOS), re-coloured on light / dark switch

        # Flags
        self.bpm_blink = False  # Blinking sevenseg background
        self.sync = True  # sync live bpm to send bpm
        self.resync = False  # resync to bar
        self.running = False
        self.retrys = 3
        self.led_counter = 3
        self.connection_ok = None  # last ping result, None = not pinged yet

        self.Copy_BPMtoOSC_ini()
        self.Read_LastSession_ini()
        self.Read_BarTrigger_settings()
        self.Read_TempoLock_settings()

        # Tempo lock (sync on): holds false readings back, fed from the audio thread
        self.tempo_lock = tempo_lock.TempoLock(self.tempo_lock_enabled, self.tempo_lock_max_jump,
                                               self.tempo_lock_hold_seconds)
        self.tempo_lock_mutex = Lock()

        # Bar trigger: counts bars at the tempo sent to Resolume, presses a key every N bars
        self.bar_flash_until = 0.0  # counter shows the "key pressed" colour until then (monotonic)
        self.bar_runner = bar_clock.BarClockRunner(self.bar_trigger_bars,
                                                   on_phrase=self.on_bar_phrase,
                                                   on_update=self.on_bar_update)
        self.InitUI()

        self.Centre()  # centre window on screen

        # bar trigger: tell the user if macOS would drop the key presses
        self.update_permission_banner()
        self.Bind(wx.EVT_ACTIVATE, self.on_activate)  # re-check when back from System Settings

        # follow light / dark mode switches (e.g. automatic appearance at sunset)
        if IS_MAC:
            self.Bind(wx.EVT_SYS_COLOUR_CHANGED, self.on_sys_colour_changed)

# PEAK METER
        self.uv_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self.OnUVTimer)

        self.uv_timer.Start(20)
        # self.peak_meter.Start(50)
        #self.peak_meter.SetData(0, 0, 1)

    def OnUVTimer(self, event):
        if self.running:
            avg = [sum(self.beatfinder.level_queue)/len(self.beatfinder.level_queue)
                   if len(self.beatfinder.level_queue) > 0 else 0]
            # print(avg)
            self.peak_meter.SetData(avg, 0, 1)
            pass

    def Copy_BPMtoOSC_ini(self):
        """First run of BPM Sync (no settings folder yet): start from the settings
        of an installed BPMtoOSC, if there are any. Only copies, BPMtoOSC's own
        file is never moved or changed.
        """
        if self.CONF_PATH.parent.exists() or not self.OLD_CONF_PATH.is_file():
            return
        try:
            self.CONF_PATH.parent.mkdir(parents=True)
            copyfile(self.OLD_CONF_PATH, self.CONF_PATH)
            print(f"Copied settings from {self.OLD_CONF_PATH}")
        except OSError as e:
            print(f"Could not copy settings from {self.OLD_CONF_PATH}: {e}")

    def Read_LastSession_ini(self):
        """Reading / creating lastsession.ini
        """
        try:
            # if no config found, create one with default values
            self.config.read(self.CONF_PATH)
            if self.config.sections() == []:
                self.config['OSC'] = {'IP': '127.000.000.001',
                                      'PORT': 7000,
                                      'RESYNC_BAR_ADRESS': '/composition/tempocontroller/resync',
                                      'BPM_ADRESS': '/composition/tempocontroller/tempo'}
                self.config['AUDIO'] = {}  # empty = system default input
        except:
            if self.retrys > 0:
                self.retrys -= 1
                print("Error reading config file. Deleting and creating new one.")
                remove(self.CONF_PATH)
                self.Read_LastSession_ini()

    def Read_BarTrigger_settings(self):
        """Bar trigger settings from [BAR_TRIGGER], invalid or missing values fall back to
        the defaults: off, 16 bars, key "w"
        """
        if not self.config.has_section('BAR_TRIGGER'):
            self.config['BAR_TRIGGER'] = {}
        section = self.config['BAR_TRIGGER']

        enabled = section.get('enabled', 'false').strip().lower()
        self.bar_trigger_enabled = enabled in ('1', 'yes', 'true', 'on')

        bars = section.get('bars', '').strip()
        self.bar_trigger_bars = int(bars) if bars.isdigit() and 1 <= int(bars) <= BARS_MAX else 16

        key = section.get('key', '').strip()
        self.bar_trigger_key = key if key in keystroke.KEYS else keystroke.DEFAULT_KEY

        self.Save_BarTrigger_settings()

    def Save_BarTrigger_settings(self):
        """Into self.config, written to lastsession.ini on close"""
        self.config['BAR_TRIGGER'] = {'enabled': str(self.bar_trigger_enabled).lower(),
                                      'bars': str(self.bar_trigger_bars),
                                      'key': self.bar_trigger_key}

    def Read_TempoLock_settings(self):
        """Tempo lock settings from [TEMPO_LOCK], invalid or missing values fall back to
        the defaults: on, max jump 10 BPM, accept a new tempo after 90 s
        """
        if not self.config.has_section('TEMPO_LOCK'):
            self.config['TEMPO_LOCK'] = {}
        section = self.config['TEMPO_LOCK']

        def number(key, low, high, default):
            value = section.get(key, '').strip()
            return int(value) if value.isdigit() and low <= int(value) <= high else default

        enabled = section.get('enabled', 'true').strip().lower()
        self.tempo_lock_enabled = enabled not in ('0', 'no', 'false', 'off')
        self.tempo_lock_max_jump = number('max_jump', 1, 50, tempo_lock.MAX_JUMP_DEFAULT)
        self.tempo_lock_hold_seconds = number('hold_seconds', 5, 120, tempo_lock.HOLD_SECONDS_DEFAULT)
        self.Save_TempoLock_settings()

    def Save_TempoLock_settings(self):
        """Into self.config, written to lastsession.ini on close"""
        self.config['TEMPO_LOCK'] = {'enabled': str(self.tempo_lock_enabled).lower(),
                                     'max_jump': str(self.tempo_lock_max_jump),
                                     'hold_seconds': str(self.tempo_lock_hold_seconds)}

    def set_tempo_lock_settings(self, enabled: bool, max_jump: int, hold_seconds: int):
        """From the settings dialog: saved, and applied from the next reading"""
        self.tempo_lock_enabled, self.tempo_lock_max_jump, self.tempo_lock_hold_seconds = enabled, max_jump, hold_seconds
        self.Save_TempoLock_settings()
        with self.tempo_lock_mutex:
            self.tempo_lock.configure(enabled, max_jump, hold_seconds)
            state = self.tempo_lock.state(monotonic())
        self.show_tempo_lock(state)

    def filter_tempo(self, raw_bpm: float) -> int:
        """Tempo to send for a detected reading (sync on, audio thread): through the tempo lock"""
        with self.tempo_lock_mutex:
            now = monotonic()
            bpm = self.tempo_lock.update(raw_bpm, now)
            state = self.tempo_lock.state(now)
        wx.CallAfter(self.show_tempo_lock, state)
        return bpm

    def reset_tempo_lock(self):
        """START, STOP and sync switched back on: lock again from scratch"""
        with self.tempo_lock_mutex:
            self.tempo_lock.reset()
            state = self.tempo_lock.state(monotonic())
        self.show_tempo_lock(state)

    def release_tempo_lock(self):
        """Manual release: a held tempo is accepted and sent at once, then it locks again"""
        with self.tempo_lock_mutex:
            accepted = self.tempo_lock.release()
            state = self.tempo_lock.state(monotonic())
        if accepted is not None and self.running and self.sync:
            self.send_bpm = accepted
            self.send_tempo(accepted // self.beat_divider)
            self.update_bpm_display(accepted // self.beat_divider, send_to="send")
        self.show_tempo_lock(state)

    def on_button_tempo_lock(self, event):
        """Click on the lock indicator: release (only while it is active)"""
        if self.running and self.sync and self.tempo_lock.enabled:
            self.release_tempo_lock()

    def show_tempo_lock(self, state=None):
        """Lock indicator (GUI thread). state: a tempo_lock.LockState, None = the last one"""
        if not self:  # frame already destroyed (queued from the audio thread)
            return
        if state is not None:
            self.tempo_lock_state = state
        state = self.tempo_lock_state
        button = self.button_tempo_lock
        text = wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNTEXT)
        grey = wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT)
        if state is None or state.status == tempo_lock.OFF or not self.sync:
            label, fill, colour = "TEMPO LOCK OFF", None, grey
        elif not self.running:
            label, fill, colour = "TEMPO LOCK", None, grey  # on, starts locking at START
        elif state.status == tempo_lock.ACQUIRING:
            label, fill, colour = f"LOCKING {min(state.acquire_count, tempo_lock.LOCK_BEATS)}/{tempo_lock.LOCK_BEATS}", None, text
        elif state.status == tempo_lock.HOLDING:
            label = (f"LOCKED {state.locked_bpm}\n"
                     f"holding {state.candidate_bpm} · {int(state.held_for)}/{state.hold_seconds} s")
            fill, colour = TEMPO_HOLDING_COLOUR, wx.WHITE
        else:
            label, fill, colour = f"LOCKED {state.locked_bpm}", TEMPO_LOCKED_COLOUR, wx.WHITE
        if button.GetLabel() != label:
            button.SetLabel(label)
        if IS_MAC:
            button.SetBackgroundColour(fill if fill is not None else button_face_colour())
            button.SetForegroundColour(colour)
            button.Refresh()

    def send_tempo(self, bpm):
        """Sends the tempo to Resolume (any thread). The bar clock follows exactly what was
        sent, so 1/2, sync on/off, TAP and +1/-1/x2/:2 change its speed like Resolume's.
        """
        self.osc_client.send_osc(self.config['OSC']['BPM_ADRESS'], bpm, map_to_resolume=True)
        if 20 < bpm < 500:  # send_osc drops other values
            self.bar_runner.set_bpm(bpm)

    def bar_trigger_ready(self) -> bool:
        """Key presses are possible here (macOS with pyobjc)"""
        return IS_MAC and keystroke.available()

    def on_bar_phrase(self):
        """End of a phrase (bar clock thread): press the key, never while stopped or disabled"""
        if not (self.running and self.bar_trigger_enabled and self.bar_trigger_ready()):
            return
        if not keystroke.is_trusted():
            print("Bar trigger: no Accessibility permission, key not sent")
            wx.CallAfter(self.update_permission_banner)
            return
        keystroke.press(self.bar_trigger_key)
        print(f"Bar trigger: pressed {self.bar_trigger_key}")
        wx.CallAfter(self.flash_bar_counter)

    def on_bar_update(self, bar):
        """New beat or change (bar clock thread): bar 1..N, None while waiting for a tempo"""
        wx.CallAfter(self.show_bar_counter, bar)

    def on_button_settings(self, event):
        """Settings dialog: bar trigger and tempo lock"""
        dialog = SettingsDialog(self, self.bar_trigger_enabled, self.bar_trigger_bars, self.bar_trigger_key,
                                self.tempo_lock_enabled, self.tempo_lock_max_jump, self.tempo_lock_hold_seconds)
        if not self.bar_trigger_ready():
            dialog.disable_bar_trigger()
        if dialog.ShowModal() == wx.ID_OK:
            enabled, bars, key = dialog.values()
            self.bar_trigger_key = key
            if bars != self.bar_trigger_bars:
                self.bar_trigger_bars = bars
                self.bar_runner.set_bars(bars)
            self.set_bar_trigger_enabled(enabled)  # saves and redraws
            self.set_tempo_lock_settings(*dialog.lock_values())
        dialog.cancel_test()
        dialog.Destroy()

    def on_button_bar_trigger(self, event):
        self.set_bar_trigger_enabled(self.button_bar_trigger.GetValue())

    def set_bar_trigger_enabled(self, enabled: bool):
        """Quick toggle and settings dialog"""
        self.bar_trigger_enabled = enabled
        self.Save_BarTrigger_settings()
        self.show_bar_trigger_state()
        self.update_permission_banner()

    def on_activate(self, event):
        event.Skip()
        if event.GetActive():
            self.update_permission_banner()

    def update_permission_banner(self):
        """Red hint with a settings button while the bar trigger is on without permission (GUI thread)"""
        if not self:
            return
        self.text_permission.SetForegroundColour(self.status_error)
        show = self.bar_trigger_enabled and self.bar_trigger_ready() and not keystroke.is_trusted()
        if self.bar_trigger_sizer.IsShown(self.permission_row) == show:
            return
        self.bar_trigger_sizer.Show(self.permission_row, show)
        self.panel.Layout()
        # grow the window if the banner doesn't fit
        needed = self.panel.GetSizer().GetMinSize()
        self.SetMinClientSize(needed)
        client = self.GetClientSize()
        if client.height < needed.height or client.width < needed.width:
            self.SetClientSize(wx.Size(max(client.width, needed.width), max(client.height, needed.height)))

    def bar_trigger_key_label(self) -> str:
        """W, SPACE, F5"""
        return self.bar_trigger_key.upper()

    def show_bar_trigger_state(self):
        """Toggle button and counter for the current settings (GUI thread)"""
        if not self:  # frame already destroyed (delayed call after a flash)
            return
        on = self.bar_trigger_enabled and self.bar_trigger_ready()
        button = self.button_bar_trigger
        button.SetValue(on)
        button.SetLabel(f"BAR TRIGGER ON  ·  {self.bar_trigger_key_label()}" if on else "BAR TRIGGER OFF")
        if IS_MAC:
            if on:
                button.SetBackgroundColour(BAR_TRIGGER_ON_COLOUR)
                button.SetForegroundColour(wx.BLACK)
            else:
                button.SetBackgroundColour(button_face_colour())
                button.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
            button.Refresh()
        self.show_bar_counter(self.bar_runner.bar() if self.running else None)

    def show_bar_counter(self, bar=None):
        """"Bar 5/16", "Bar –/16" while stopped or waiting for a tempo. Greyed out while off."""
        if not self:  # frame already destroyed (queued from the clock thread)
            return
        if not self.running:
            bar = None
        text = f"Bar {bar if bar else '–'}/{self.bar_trigger_bars}"
        if self.text_bar_counter.GetLabel() != text:
            self.text_bar_counter.SetLabel(text)
        on = self.bar_trigger_enabled and self.bar_trigger_ready()
        if monotonic() < self.bar_flash_until:
            dark = IS_MAC and wx.SystemSettings.GetAppearance().IsDark()
            colour = BAR_TRIGGER_ON_COLOUR if dark else wx.Colour(190, 100, 0)
        else:
            colour = wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT if on else wx.SYS_COLOUR_GRAYTEXT)
        if self.text_bar_counter.GetForegroundColour() != colour:
            self.text_bar_counter.SetForegroundColour(colour)
            self.text_bar_counter.Refresh()

    def flash_bar_counter(self):
        """Shows that the key was just pressed (GUI thread)"""
        if not self:
            return
        self.bar_flash_until = monotonic() + 0.4
        self.show_bar_counter(self.bar_runner.bar() if self.running else None)
        wx.CallLater(450, self.show_bar_trigger_state)  # back to the normal colour

    def InitUI(self):
        """Actual GUI Setup of main config Window
        """

        panel = wx.Panel(self)
        self.panel = panel
        sizer = wx.GridBagSizer(14, 4)
        
        # 7seg background blink
        self.init_theme()
        #self.bg_b = (220, 220, 220), self.bg_grey

        buttonfont = wx.Font(20, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.BOLD)

        # Title Connect to Box
        self.ip_stuff_sizer = wx.StaticBoxSizer(wx.HORIZONTAL, panel, label="OSC Adress and Port")
        #title_connect = wx.StaticText(panel, label="OSC Adress and Port")

        # Textbox IP-Adress
        if IS_MAC:
            # plain text field, the masked IpAddrCtrl is unreliable on Cocoa
            self.text_ip = wx.TextCtrl(panel, value=osc_client.normalize_ip(self.config['OSC']['IP']), size=(140, -1))
            self.text_ip.SetToolTip("IPv4 address, e.g. 192.168.1.10")
            self.text_ip.Bind(wx.EVT_TEXT, self.on_ip_text)
            self.text_ip.Bind(wx.EVT_KILL_FOCUS, self.on_ip_focus_lost)
        else:
            self.text_ip = ipctrl.IpAddrCtrl(panel)
            self.text_ip.SetValue(self.config['OSC']['IP'])
        self.ip_stuff_sizer.Add(self.text_ip, 0, wx.LEFT | wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, border=5)

        # Numberbox Port
        self.text_port = wx.SpinCtrl(panel)
        self.text_port.SetMax(65535)
        self.text_port.SetMin(0)
        self.text_port.SetValue(self.config['OSC']['PORT'])
        self.ip_stuff_sizer.Add(self.text_port, 0, wx.LEFT | wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, border=5)
        
        #self.ip_stuff_sizer.AddStretchSpacer()

        """# Textbox OSC Adress
        self.osc_adress_box = wx.TextCtrl(panel, value=self.config['OSC']['BPM_ADRESS'])
        self.ip_stuff_sizer.Add(self.osc_adress_box, 0, wx.LEFT | wx.RIGHT | wx.ALIGN_CENTER, border=5)
        # self.ip_stuff_sizer.AddStretchSpacer()

        # Send Value Selection
        self.send_format = wx.Choice(panel, choices=["Resolume BPM", "Actual BPM", "True / False"])
        print(self.config['OSC']['BPM_SEND_FORMAT'])
        self.send_format.SetSelection(int(self.config['OSC']['BPM_SEND_FORMAT']))
        self.ip_stuff_sizer.Add(self.send_format, 0, wx.LEFT | wx.ALIGN_CENTER, border=5)"""

        # Text Connectionstatus
        self.text_connection = wx.StaticText(panel, label="", style=wx.ALIGN_RIGHT | wx.ALIGN_BOTTOM)
        self.text_connection.SetFont(wx.Font(12, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.BOLD))
        if not IS_MAC:  # transparent on macOS, a fixed light background clashes with dark mode
            self.text_connection.SetBackgroundColour(self.bg_grey)
        # Enter current status after trying to connect with ini information
        self.ip_stuff_sizer.Add(self.text_connection, 2, wx.LEFT | wx.RIGHT | wx.ALIGN_CENTER_VERTICAL, border=5)

        

        # Button Ping
        self.button_ping = wx.Button(panel, wx.ID_ANY, label="Ping")
        self.ip_stuff_sizer.Add(self.button_ping, 0, wx.RIGHT | wx.LEFT | wx.ALIGN_CENTER_VERTICAL, border=5)
        self.Bind(wx.EVT_BUTTON, self.on_button_ping, self.button_ping)
        
        # Settings (bar trigger), top right
        top_row = wx.BoxSizer(wx.HORIZONTAL)
        top_row.Add(self.ip_stuff_sizer, 1, wx.EXPAND)
        self.button_settings = self.new_button(panel, '⚙')
        self.button_settings.SetFont(wx.Font(22, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.NORMAL))
        self.button_settings.SetMinSize(wx.Size(48, 48))
        self.button_settings.SetToolTip('Settings')
        self.Bind(wx.EVT_BUTTON, self.on_button_settings, self.button_settings)
        top_row.Add(self.button_settings, 0, wx.LEFT | wx.TOP, border=10)
        sizer.Add(top_row, pos=(0, 0), span=(2, 4), flag=wx.EXPAND | wx.TOP | wx.LEFT | wx.RIGHT, border=10)
        #sizer.Add(self.ip_stuff_sizer, pos=(1, 0), span=(1, 4), flag=wx.EXPAND, border=10)

        # Title Open File
        audiosizer = wx.StaticBoxSizer(wx.HORIZONTAL, panel, label="Audio Input Device")

        # Audio device selection
        self.audio_selection = wx.ComboBox(panel, style=wx.CB_READONLY)
        self.on_button_reload(None)  # fill combobox with devices and select last used one

        audiosizer.Add(self.audio_selection, 2, wx.EXPAND | wx.ALL, border=5)

# PEAK METER
        self.peak_meter = PM.PeakMeterCtrl(panel, -1, style=wx.SIMPLE_BORDER, agwStyle=PM.PM_HORIZONTAL)
        self.peak_meter.SetMeterBands(1, 48)
        self.peak_meter.SetFalloffEffect(False)
        self.peak_meter.SetBandsColour((150, 220, 150), (255, 255, 150), (220, 150, 150))
        if IS_MAC:
            # dB scale: green below -18 dBFS, yellow up to -6 dBFS, red above
            self.peak_meter.SetRangeValue(int(beatfinder.db_to_meter(-18)), int(beatfinder.db_to_meter(-6)), 100)
            self.peak_meter.SetData([0], 0, 1)  # bands start full otherwise
        else:
            self.peak_meter.SetRangeValue(20, 60, 80)
        #self.peak_meter.SetData([0], 0, 1)

        audiosizer.Add(self.peak_meter, 2, wx.EXPAND | wx.ALL | wx.FIXED_MINSIZE, border=5)

        sizer.Add(audiosizer, pos=(2, 0), span=(1, 4), flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=10)

        # Disabled reload button as pyaudio needs a complete restart to reload devices
        """ # Button Reload devices
        self.button_reload = wx.Button(panel, wx.ID_ANY, label="Reload")
        sizer.Add(self.button_reload, pos=(3, 3), flag=wx.TOP | wx.RIGHT, border=10)
        self.Bind(wx.EVT_BUTTON, self.on_button_reload, self.button_reload)"""

# SEPARATOR
        line1 = wx.StaticLine(panel)
        sizer.Add(line1, pos=(3, 0), span=(1, 4), flag=wx.EXPAND, border=10)

# BEAT LEDS

        beat_led_sizer = wx.BoxSizer(wx.HORIZONTAL)

        self.leds = []

        for i in range(4):
            #led = wx.TextCtrl(panel, value="", style=wx.TE_READONLY | wx.BORDER_STATIC)
            led = wx.StaticText(panel, label="", style=wx.BORDER_STATIC)
            led.SetFont(wx.Font(15, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.BOLD))
            led.SetBackgroundColour((50, 0, 0))
            self.leds.append(led)

        for led in self.leds:
            beat_led_sizer.Add(led, 1, wx.EXPAND | wx.RIGHT | wx.LEFT, border=5)

        sizer.Add(beat_led_sizer, pos=(4, 0), span=(1, 4), flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=5)

# BAR TRIGGER: quick on/off and the live bar counter
        self.bar_trigger_sizer = wx.BoxSizer(wx.VERTICAL)
        bar_trigger_row = wx.BoxSizer(wx.HORIZONTAL)
        if IS_MAC:
            self.button_bar_trigger = FlatToggleButton(panel, label='BAR TRIGGER OFF')
            self.Bind(wx.EVT_BUTTON, self.on_button_bar_trigger, self.button_bar_trigger)
        else:
            self.button_bar_trigger = wx.ToggleButton(panel, label='BAR TRIGGER OFF')
            self.Bind(wx.EVT_TOGGLEBUTTON, self.on_button_bar_trigger, self.button_bar_trigger)
        self.button_bar_trigger.SetFont(wx.Font(14, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.BOLD))
        self.button_bar_trigger.SetMinSize(wx.Size(-1, 40))
        bar_trigger_row.Add(self.button_bar_trigger, 2, wx.EXPAND | wx.RIGHT, border=10)

        self.text_bar_counter = wx.StaticText(panel, label='', style=wx.ALIGN_CENTRE_HORIZONTAL | wx.ST_NO_AUTORESIZE)
        self.text_bar_counter.SetFont(wx.Font(20, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.BOLD))
        self.text_bar_counter.SetMinSize(self.text_bar_counter.GetTextExtent(f'Bar {BARS_MAX}/{BARS_MAX}'))
        bar_trigger_row.Add(self.text_bar_counter, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, border=10)

        # TEMPO LOCK indicator, click = release
        lock_font = wx.Font(13, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.BOLD)
        if IS_MAC:
            self.button_tempo_lock = FlatButton(panel, 'TEMPO LOCK OFF')
        else:
            self.button_tempo_lock = wx.Button(panel, label='TEMPO LOCK OFF')
        self.button_tempo_lock.SetFont(lock_font)
        widest = self.button_tempo_lock.GetFullTextExtent('holding 200 · 120/120 s', lock_font)[0]
        self.button_tempo_lock.SetMinSize(wx.Size(widest + 24, 48))
        self.button_tempo_lock.SetToolTip(
            "Tempo lock (sync on): holds false tempo readings back, e.g. in breakdowns.\n"
            "Click to release it: a held tempo is accepted at once, then it locks again after 8 beats.\n"
            "The numbers are detected tempos, before the 1/2 halving.")
        self.Bind(wx.EVT_BUTTON, self.on_button_tempo_lock, self.button_tempo_lock)
        bar_trigger_row.Add(self.button_tempo_lock, 0, wx.EXPAND)
        self.bar_trigger_sizer.Add(bar_trigger_row, 0, wx.EXPAND)
        self.tempo_lock_state = None  # last state shown
        self.show_tempo_lock(self.tempo_lock.state(monotonic()))

        # shown while the bar trigger is on but macOS would drop its key presses
        self.permission_row = wx.BoxSizer(wx.HORIZONTAL)
        self.text_permission = wx.StaticText(panel, label=(
            f"Key presses are blocked: allow {accessibility_app_name(short=True)}\n"
            "in Privacy && Security → Accessibility"))
        self.text_permission.SetFont(self.text_permission.GetFont().Bold())
        self.permission_row.Add(self.text_permission, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        button_permission = wx.Button(panel, label='Open Accessibility Settings')
        button_permission.Bind(wx.EVT_BUTTON, open_accessibility_settings)
        self.permission_row.Add(button_permission, 0, wx.ALIGN_CENTER_VERTICAL)
        self.bar_trigger_sizer.Add(self.permission_row, 0, wx.EXPAND | wx.TOP, 8)
        self.bar_trigger_sizer.Hide(self.permission_row)
        if not self.bar_trigger_ready():
            self.button_bar_trigger.Disable()
            self.button_bar_trigger.SetToolTip('The bar trigger is only available on macOS')
        self.show_bar_trigger_state()

        sizer.Add(self.bar_trigger_sizer, pos=(5, 0), span=(1, 4), flag=wx.EXPAND | wx.LEFT | wx.RIGHT, border=10)

# SEVEN SEGMENT DISPLAYS
        sevenseg_sizer = wx.BoxSizer(orient=wx.HORIZONTAL)

        self.live_disp = (SevenSegmentDisp(panel), SevenSegmentDisp(panel), SevenSegmentDisp(panel))
        self.send_disp = (SevenSegmentDisp(panel), SevenSegmentDisp(panel), SevenSegmentDisp(panel))

        # DISPLAY 1
        bpm_box_live = wx.StaticBoxSizer(wx.HORIZONTAL, panel, label="LIVE")
        for digit in self.live_disp:
            digit.SetTilt(5)
            digit.SetColours(segment_on=self.seg_on_live, background=self.bg_a[0], segment_off=self.bg_a[1])
            digit.SetGeometry(width=38, height=38, thickness=10, separation=2)
            digit.EnableDot(False)
            digit.EnableColon(False)
            digit.SetValue("-")
            bpm_box_live.Add(digit, 1, wx.EXPAND | wx.DOWN, 5)

        # DISPLAY 2
        bpm_box_sending = wx.StaticBoxSizer(wx.HORIZONTAL, panel, label="SEND")
        for digit in self.send_disp:
            digit.SetTilt(5)
            digit.SetColours(segment_on=self.seg_on_send, background=self.bg_a[0], segment_off=self.bg_a[1])
            digit.SetGeometry(width=38, height=38, thickness=10, separation=2)
            digit.EnableDot(False)
            digit.EnableColon(False)
            digit.SetValue("-")
            bpm_box_sending.Add(digit, 1, wx.EXPAND | wx.DOWN, 5)

        sevenseg_sizer.Add(bpm_box_live, 3, wx.EXPAND | wx.LEFT, 10)
        

# SYNC BUTTON
        self.sevenseg_button_sizer = wx.BoxSizer(orient=wx.VERTICAL)
        if IS_MAC:
            # filled green "SYNC ON" / red "SYNC OFF", native buttons ignore colours on macOS
            self.button_sync = FlatToggleButton(panel, label='SYNC\nON')
            self.Bind(wx.EVT_BUTTON, self.on_button_sync, self.button_sync)
        else:
            self.button_sync = wx.ToggleButton(panel, label='S\nY\nN\nC')  # \n➜
            self.Bind(wx.EVT_TOGGLEBUTTON, self.on_button_sync, self.button_sync)
        self.set_sync_colours(True)
        self.button_sync.SetValue(True)
        #self.button_sync.SetFont(wx.Font(25, family=wx.DEFAULT, style=wx.NORMAL, weight=wx.BOLD))
        self.button_sync.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_sync)
        #sevenseg_sizer.Add(self.button_sync, 1, wx.EXPAND | wx.UP, 5)
        self.sevenseg_button_sizer.Add(self.button_sync, 3, wx.EXPAND, 5)
        
# Live Halftime Button
        self.button_halftime = wx.ToggleButton(panel, label='1/2')
        self.button_halftime.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_halftime)
        self.sevenseg_button_sizer.Add(self.button_halftime, 1, wx.EXPAND, 5)
        self.Bind(wx.EVT_TOGGLEBUTTON, self.on_button_halftime, self.button_halftime)
        
        # add the sevensesg button sizer between the displays
        sevenseg_sizer.Add(self.sevenseg_button_sizer, 1, wx.EXPAND | wx.UP, 5)
        sevenseg_sizer.Add(bpm_box_sending, 3, wx.EXPAND | wx.RIGHT, 10)

        sizer.Add(sevenseg_sizer, pos=(6, 0), span=(3, 4), flag=wx.EXPAND, border=10)


# BUTTONS: |  RE-   | +1 | -1 |
#          | SYNC   | x2 | /2 |
#         |  >||   |  TAP    |

# up/down/x2/:2 BUTTONS
        button_sizer = wx.BoxSizer(orient=wx.VERTICAL)

        sub_button_sizer_top = wx.BoxSizer(orient=wx.HORIZONTAL)

        sub_button_sizer_top_vert_1 = wx.BoxSizer(orient=wx.VERTICAL)
        sub_button_sizer_top_vert_2 = wx.BoxSizer(orient=wx.VERTICAL)

        self.button_plus_one = self.new_button(panel, '+1')
        self.button_plus_one.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_plus_one)
        sub_button_sizer_top_vert_2.Add(self.button_plus_one, 1, flag=wx.EXPAND, border=10)
        self.Bind(wx.EVT_BUTTON, self.on_button_plus_one, self.button_plus_one)

        self.button_minus_one = self.new_button(panel, '-1')
        self.button_minus_one.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_minus_one)
        sub_button_sizer_top_vert_1.Add(self.button_minus_one, 1, flag=wx.EXPAND, border=10)
        self.Bind(wx.EVT_BUTTON, self.on_button_minus_one, self.button_minus_one)

        self.button_double = self.new_button(panel, 'x2')
        self.button_double.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_double)
        sub_button_sizer_top_vert_2.Add(self.button_double, 1, flag=wx.EXPAND, border=10)
        self.Bind(wx.EVT_BUTTON, self.on_button_double, self.button_double)

        self.button_half = self.new_button(panel, '/2')
        self.button_half.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_half)
        sub_button_sizer_top_vert_1.Add(self.button_half, 1, flag=wx.EXPAND, border=10)
        self.Bind(wx.EVT_BUTTON, self.on_button_half, self.button_half)

# RESYNC BUTTON

        self.button_resync = self.new_button(panel, 'RESYNC BAR')
        self.button_resync.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_resync)
        #sizer.Add(self.button_resync, pos=(12, 2), span=(2, 2),flag=wx.EXPAND | wx.ALL ^ wx.TOP, border=10)
        sub_button_sizer_top.Add(self.button_resync, 2, flag=wx.EXPAND, border=10)
        self.Bind(wx.EVT_BUTTON, self.on_button_resync, self.button_resync)

        sub_button_sizer_top.Add(sub_button_sizer_top_vert_1, 1, flag=wx.EXPAND, border=10)
        sub_button_sizer_top.Add(sub_button_sizer_top_vert_2, 1, flag=wx.EXPAND, border=10)

# START STOP & TAP BUTTON (BPM) BUTTON
        sub_button_sizer_bot = wx.BoxSizer(orient=wx.HORIZONTAL)

        if IS_MAC:
            # label switches to STOP while running, native buttons ignore colours on macOS
            self.button_startstop = FlatToggleButton(panel, label='START')
            self.set_startstop_colours(False)
            self.Bind(wx.EVT_BUTTON, self.on_button_startstop, self.button_startstop)
        else:
            self.button_startstop = wx.ToggleButton(panel, label='START / STOP')
            self.Bind(wx.EVT_TOGGLEBUTTON, self.on_button_startstop, self.button_startstop)
        self.button_startstop.SetFont(buttonfont)
        #sizer.Add(self.button_startstop, pos=(12, 0), span=(2, 2),flag=wx.EXPAND | wx.ALL ^ wx.TOP, border=10)
        sub_button_sizer_bot.Add(self.button_startstop, 1, flag=wx.EXPAND, border=10)

        self.button_tap = self.new_button(panel, 'TAP')
        self.button_tap.SetFont(buttonfont)
        self.buttons_to_disable.append(self.button_tap)
        sub_button_sizer_bot.Add(self.button_tap, 1, flag=wx.EXPAND, border=10)
        #sizer.Add(self.button_tap, pos=(8, 0), span=(3, 4), flag=wx.EXPAND | wx.ALL ^ wx.TOP, border=10)
        self.Bind(wx.EVT_BUTTON, self.on_button_tap, self.button_tap)

        button_sizer.Add(sub_button_sizer_top, 3, flag=wx.EXPAND | wx.TOP, border=-5)
        button_sizer.Add(sub_button_sizer_bot, 3, flag=wx.EXPAND, border=10)
        sizer.Add(button_sizer, pos=(9, 0), span=(7, 4), flag=wx.EXPAND | wx.ALL ^ wx.TOP, border=10)

        for b in self.buttons_to_disable:
            b.Disable()

        # some window properties
        self.Bind(wx.EVT_CLOSE, self.close)
        if not IS_MAC:
            self.SetMinSize(wx.Size(645, 650))
            self.SetMaxSize(wx.Size(950, 750))
        # self.SetBackgroundColour((92,92,92))
        sizer.AddGrowableCol(2)
        sizer.AddGrowableRow(8)
        panel.SetSizer(sizer)
        sizer.Fit(self)

        if IS_MAC:
            # never smaller than the laid out content (fonts and controls differ from Windows),
            # open at least as large as the Windows window
            fitted = self.GetSize()
            self.SetMinSize(fitted)
            self.SetMaxSize(wx.Size(max(fitted.width, 1200), max(fitted.height, 900)))
            self.SetSize(wx.Size(max(fitted.width, 645), max(fitted.height, 650)))

    def on_button_plus_one(self, event):
        self.on_button_halftime(None, reset=True)
        self.next_led()
        if self.sync:
            self.switch_sync(False)
        if self.send_bpm < 499:
            self.send_bpm += 1
            self.update_bpm_display(self.send_bpm, send_to="send")

    def on_button_minus_one(self, event):
        self.on_button_halftime(None, reset=True)
        if self.sync:
            self.switch_sync(False)
        if self.send_bpm > 20:
            self.send_bpm -= 1
            self.update_bpm_display(self.send_bpm, send_to="send")

    def on_button_double(self, event):
        self.on_button_halftime(None, reset=True)
        if self.sync:
            self.switch_sync(False)
        if self.send_bpm*2 <= 500:
            self.send_bpm *= 2
            self.update_bpm_display(self.send_bpm, send_to="send")

    def on_button_half(self, event):
        self.on_button_halftime(None, reset=True)
        if self.sync:
            self.switch_sync(False)
        if self.send_bpm/2 >= 20:
            self.send_bpm = round(self.send_bpm/2)
            self.update_bpm_display(self.send_bpm, send_to="send")

    def on_button_halftime(self, event, reset=False):
        if reset:
            self.button_halftime.SetValue(False)
        
        self.beat_divider = 2 if self.button_halftime.GetValue() else 1


    def on_button_reload(self, event):
        """Reloads the audio devices"""

        self.audio_selection.Clear()
        self.input_devices = list()
        names = list()

        # host api 0 is MME on Windows and Core Audio on macOS
        info = self.audio.get_host_api_info_by_index(0)
        numdevices = info.get('deviceCount')
        default_device = info.get('defaultInputDevice')

        for i in range(numdevices):
            device = self.audio.get_device_info_by_host_api_device_index(0, i)
            if device.get('maxInputChannels') > 0:
                # combobox position != device index (Core Audio mixes inputs and outputs)
                self.input_devices.append(device.get('index'))
                names.append(device.get('name'))

                if device.get('index') != default_device:
                    self.audio_selection.Append(device.get('name'))
                else:
                    self.audio_selection.Append("DEFAULT: " + device.get('name'))
        # self.audio_selection.Append(str(i) + " - " + self.audio.get_device_info_by_host_api_device_index(0, i).get('name'))

        # if function gets called from read last session
        if event is None and names:
            saved_name = self.config['AUDIO'].get('device_name')
            saved_index = self.config['AUDIO'].get('device_index', '')

            if saved_name in names:
                selection = names.index(saved_name)
            elif saved_index.isdigit() and int(saved_index) < len(names):  # lastsession.ini from older versions
                selection = int(saved_index)
            elif default_device in self.input_devices:
                selection = self.input_devices.index(default_device)
            else:
                selection = 0
            self.audio_selection.SetSelection(selection)

        """if event is not None:
            self.audio_selection.Popup()"""

    def on_button_tap(self, event):
        """count time between taps and calculate bpm\n
        Args:
            event (ex.EVENT): unused
        """

        # calculate only after 2+ tabs
        if len(self.last_tap) > 1:

            # add time and timedelta to list
            self.last_tap.append((time(), time() - self.last_tap[-1][0]))

            # Clear if previous taps are too old
            if time() - self.last_tap[-2][0] > 1:
                self.last_tap = [self.last_tap[-1]]

            else:
                # disable sync if it was enabled
                # this also starts the osc sending thread
                if self.sync:
                    self.switch_sync(False)

                # Calculate the BPM, set variable for thread and display it
                self.send_bpm = round(60 / (sum([x[1] for x in self.last_tap[1:]]) / len(self.last_tap[1:])))
                self.update_bpm_display(self.send_bpm, send_to="send")

        elif len(self.last_tap) == 1:
            self.last_tap.append((time(), time() - self.last_tap[-1][0]))

        else:
            # if no taps yet, add first tap
            self.last_tap.append((time(), None))

    def on_button_sync(self, event):
        self.switch_sync(self.button_sync.GetValue())
        if not IS_MAC:  # would paint the self drawn button in the display colour on macOS
            self.button_resync.BackgroundColour = self.bg_grey

    def on_button_resync(self, event):
        # reset bar animation
        self.next_led(reset=True)

        # bar trigger counts from here, like Resolume
        self.bar_runner.resync()

        # reset bpm timer
        self.resync = True
        self.bpm_thread_wait_and_terminate.set()

        if self.beatfinder:
            self.beatfinder.resync_bar()

        self.resync = False
        self.bpm_thread_wait_and_terminate.clear()

    def on_button_startstop(self, event):
        """Starts and stops the audio and OSC stream

        Args:
            event (wx.EVENT): unused
        """
        if self.button_startstop.GetValue():
            selection = self.audio_selection.GetSelection()
            if selection == wx.NOT_FOUND:
                print("No audio input device selected")
                self.button_startstop.SetValue(False)
                return

            if IS_MAC:
                ip = self.validated_ip()
                if ip is None:
                    self.button_startstop.SetValue(False)
                    return

            print("Starting")
            device_index = self.input_devices[selection]

            # save input to config
            self.config['AUDIO']['device_index'] = str(selection)
            self.config['AUDIO']['device_name'] = self.audio.get_device_info_by_index(device_index).get('name')
            if IS_MAC:
                self.config['OSC']['IP'] = ip
            else:
                self.config['OSC']['IP'] = self.text_ip.GetValue().replace(" ", "")
            self.config['OSC']['PORT'] = str(self.text_port.GetValue())

            # create worker instances
            self.osc_client = osc_client.OSCclient(self.config['OSC']['IP'], int(self.config['OSC']['PORT']))
            self.beatfinder = beatfinder.BeatDetector(self.osc_client, device_index, parent=self)

            # gui changes
            self.set_startstop_colours(True)
            self.audio_selection.Disable()
            for b in self.buttons_to_disable:
                b.Enable()

            self.running = True
            self.reset_tempo_lock()

            # bar 1 starts now. With sync on the tempo comes with the first detected beat, with sync
            # off Resolume already has send_bpm (the send thread only sends changes)
            self.bar_runner.start(bpm=None if self.sync else self.send_bpm)

        else:
            print("Stopping")

            self.running = False
            self.bar_runner.stop()
            self.reset_tempo_lock()
            self.show_bar_counter(None)

            # delete worker instances
            self.beatfinder.close()
            del self.beatfinder
            self.beatfinder = None
            del self.osc_client
            self.osc_client = None

            # gui changes
            self.audio_selection.Enable()
            for b in self.buttons_to_disable:
                b.Disable()
            self.set_startstop_colours(False)
            self.peak_meter.SetData([0], 0, 1)
            self.update_bpm_display("---", send_to="both")

    def on_button_ping(self, event):
        '''Establish Websocket connection
            - Create Websocket connection
            - Set Status in Interface wether connected, connecting or connection error
        '''
        # set gui status: connecting
        wx.SetCursor(wx.Cursor(wx.CURSOR_WAIT))
        self.button_ping.Disable()
        #self.text_connection.SetForegroundColour((255, 206, 13))
        #self.text_connection.SetLabel("Pinging...")
        self.ip_stuff_sizer.Layout()

        # save input to config
        if IS_MAC:
            ip = self.validated_ip()
            if ip is None:
                wx.SetCursor(wx.Cursor(wx.CURSOR_DEFAULT))
                self.button_ping.Enable()
                return
            self.config['OSC']['IP'] = ip
        else:
            self.config['OSC']['IP'] = self.text_ip.GetValue()
        self.config['OSC']['PORT'] = str(self.text_port.GetValue())

        # send ping (with a short timeout, an unreachable host would otherwise block the GUI)
        ip = osc_client.normalize_ip(self.config['OSC']['IP'])
        if system().lower() == 'windows':
            command = ['ping', '-n', '1', '-w', '2000', ip]  # timeout in ms
        elif system().lower() == 'darwin':
            command = ['ping', '-c', '1', '-t', '2', ip]  # timeout in s
        else:
            command = ['ping', '-c', '1', '-W', '2', ip]  # timeout in s

        # success
        if call(command) == 0:
            self.connection_ok = True
            self.text_connection.SetForegroundColour(self.status_ok)
            self.text_connection.SetLabel("Reachable")
            self.ip_stuff_sizer.Layout()

        # no answer
        else:
            print('No ping answer')
            self.connection_ok = False
            self.text_connection.SetForegroundColour(self.status_error)
            self.text_connection.SetLabel("Unreachable")
            self.ip_stuff_sizer.Layout()

        # gui restore
        wx.SetCursor(wx.Cursor(wx.CURSOR_DEFAULT))
        self.button_ping.Enable()

    def validated_ip(self):
        """Checks the IP text field (macOS)

        Returns:
            str | None: normalized IPv4 address, None (and "Invalid IP" status) if invalid
        """
        ip = osc_client.parse_ip(self.text_ip.GetValue())
        if ip is None:
            self.connection_ok = False
            self.text_connection.SetForegroundColour(self.status_error)
            self.text_connection.SetLabel("Invalid IP")
            self.ip_stuff_sizer.Layout()
        else:
            self.text_ip.ChangeValue(ip)
        return ip

    def on_ip_text(self, event):
        """Shows the IP in red while it isn't a valid IPv4 address (macOS)"""
        valid = osc_client.parse_ip(self.text_ip.GetValue()) is not None
        self.text_ip.SetForegroundColour(
            wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOWTEXT) if valid else self.status_error)
        self.text_ip.Refresh()

    def on_ip_focus_lost(self, event):
        """Strips leading zeros once editing is done (macOS)"""
        event.Skip()
        ip = osc_client.parse_ip(self.text_ip.GetValue())
        if ip is not None and ip != self.text_ip.GetValue():
            self.text_ip.ChangeValue(ip)

    def switch_sync(self, state: bool):
        """Changes state of sync flag and button\n
        Starts thread to emit "send bpm" 

        Args:
            state (bool): State to switch to
        """
        #stop sync
        if not state and self.sync:
            self.bpm_thread_wait_and_terminate.clear()  # clearing thread terminating event
            self.sync = False
            self.set_sync_colours(False)
            # self.button_sync.SetLabel('❌')
            
            self.button_sync.SetValue(False)
            
            #must be called first to get the beat_divider into the thread
            self.no_sync_send_thread = Thread(target=self.send_thread_when_no_sync, daemon=True)
            self.no_sync_send_thread.start()
            
            #self.button_halftime.SetValue(False)
            self.button_halftime.Disable()
            self.show_tempo_lock()  # inactive while sync is off
            #self.on_button_halftime(None)

        #start sync
        elif state and not self.sync:
            self.bpm_thread_wait_and_terminate.set()  # setting thread terminating event
            self.reset_tempo_lock()  # back to automatic tempo: lock again from scratch
            self.sync = False
            self.sync = True
            self.set_sync_colours(True)
            # self.button_sync.SetLabel('➜')
            self.button_sync.SetValue(True)
            
            self.button_halftime.SetValue(True if self.beat_divider == 2 else False)
            self.button_halftime.Enable()
        else:
            print("Sync state already set to {}".format(state))

    def init_theme(self):
        """Colours for the seven segment displays and the connection status.
        macOS follows the system appearance (light / dark), Windows keeps the original colours.
        """
        if IS_MAC:
            dark = wx.SystemSettings.GetAppearance().IsDark()
            self.bg_grey = wx.SystemSettings.GetColour(wx.SYS_COLOUR_WINDOW)
            self.bg_a = (self.bg_grey, self.bg_grey.ChangeLightness(118 if dark else 88))  # (background, segment off)
            self.seg_on_live = wx.Colour(0, 190, 200) if dark else wx.Colour(0, 71, 77)
            self.seg_on_send = wx.Colour(235, 60, 60) if dark else wx.Colour(85, 0, 0)
            self.status_ok = wx.Colour(80, 220, 80) if dark else wx.Colour(0, 140, 0)
            self.status_error = wx.Colour(255, 90, 90) if dark else wx.Colour(200, 0, 0)
        else:
            self.bg_grey = wx.Colour(240, 240, 240)
            self.bg_a = (self.bg_grey,(220, 220, 220))
            self.seg_on_live = (0, 71, 77)
            self.seg_on_send = (85, 0, 0)
            self.status_ok = (0, 184, 0)
            self.status_error = (220, 0, 0)

    def on_sys_colour_changed(self, event):
        """Re-colours the custom drawn parts when macOS switches between light and dark mode"""
        event.Skip()
        self.init_theme()
        for disp, segment_on in ((self.live_disp, self.seg_on_live), (self.send_disp, self.seg_on_send)):
            for digit in disp:
                digit.SetColours(segment_on=segment_on, background=self.bg_a[0], segment_off=self.bg_a[1])
        if self.connection_ok is not None:
            self.text_connection.SetForegroundColour(self.status_ok if self.connection_ok else self.status_error)
        self.set_startstop_colours(self.running)
        for button in self.flat_buttons:
            self.set_button_colours(button)
        self.on_ip_text(None)
        self.show_bar_trigger_state()
        self.update_permission_banner()
        self.text_permission.Refresh()
        self.show_tempo_lock()

    def new_button(self, parent, label: str):
        """Creates a push button, self drawn on macOS where native buttons don't stretch vertically

        Args:
            parent (wx.Window): parent window
            label (str): button label
        """
        if not IS_MAC:
            return wx.Button(parent, label=label)
        button = FlatButton(parent, label)
        self.set_button_colours(button)
        self.flat_buttons.append(button)
        return button

    def set_button_colours(self, button):
        """Colours a self drawn button like a regular button of the current light / dark mode"""
        button.SetBackgroundColour(button_face_colour())
        button.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNTEXT))
        button.Refresh()

    def set_sync_colours(self, state: bool):
        """Shows the sync state on the SYNC button

        Args:
            state (bool): sync on (green) or off (red)
        """
        if IS_MAC:
            self.button_sync.SetLabel('SYNC\nON' if state else 'SYNC\nOFF')
            self.button_sync.SetBackgroundColour(SYNC_ON_COLOUR if state else SYNC_OFF_COLOUR)
            self.button_sync.SetForegroundColour(wx.WHITE)
            self.button_sync.Refresh()
        else:
            self.button_sync.SetForegroundColour((150, 220, 150) if state else (220, 150, 150))

    def set_startstop_colours(self, running: bool):
        """Shows the running state on the START/STOP button

        Args:
            running (bool): audio analysis running
        """
        if IS_MAC:
            self.button_startstop.SetLabel('STOP' if running else 'START')
            self.button_startstop.SetBackgroundColour(RUNNING_COLOUR if running else button_face_colour())
            self.button_startstop.SetForegroundColour(
                wx.WHITE if running else wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNTEXT))
            self.button_startstop.Refresh()
        else:
            self.button_startstop.SetBackgroundColour((220, 150, 150) if running else wx.NullColour)

    def update_bpm_display(self, bpm, send_to: str = "both", Blink=False):
        """Iterates through digits and sets them accordinglly

        Args:
            bpm (int | str): bpm value to set
            send_to (str): wich display to update, can be "both", "live" or "send". Defaults to "both."
            Blink (bool, optional): wether the background should alternate color. Defaults to False.
        """
        # convert to array of chars

        def set_digits(bpm, send_to):
            if not self:  # frame already destroyed
                return

            bpm_digits = [d for d in str(bpm)]
            bpm_digits.reverse()

            def send_to_disp(disp):
                """actual update function

                Args:
                    disp (self.live_disp | self.send_disp): display to update
                """
                # set new background color
                new_bg = self.bg_a[::-1] if disp[0].GetColours()['background'] == self.bg_grey else self.bg_a
                
                for i, digit in enumerate(disp):

                    # set 0 in front if bpm has less than 3 digits
                    if len(bpm_digits) > 2:
                        digit.SetValue(bpm_digits[2-i])
                    else:
                        digit.SetValue(bpm_digits[2-i] if i > 0 else 0)

                    # blinking background
                    if Blink:
                        digit.SetColours(background=new_bg[0], segment_off=new_bg[1])


            # send to display
            if send_to == "both":
                send_to_disp(self.live_disp)
                send_to_disp(self.send_disp)
            elif send_to == "send":
                send_to_disp(self.send_disp)
            elif send_to == "live":
                send_to_disp(self.live_disp)

            self.bpm_blink = not (self.bpm_blink)

        # widgets may only be touched from the GUI thread (crashes on macOS otherwise)
        if wx.IsMainThread():
            set_digits(bpm, send_to)
        else:
            wx.CallAfter(set_digits, bpm, send_to)

    def next_led(self, reset=False):

        def set_leds(rst):
            if not self:  # frame already destroyed
                return
            def set_background(led, color: tuple):
                # need to update label to see changes
                led.SetBackgroundColour(color)
                led.Refresh()
            if rst:
                set_background(self.leds[0], (200, 0, 0))
                set_background(self.leds[1], (50, 0, 0))
                set_background(self.leds[2], (50, 0, 0))
                set_background(self.leds[3], (50, 0, 0))
                if self.led_counter == 0:
                    self.led_counter = -1
                else:
                    self.led_counter = 3
            if self.led_counter < 3:
                set_background(self.leds[self.led_counter], (50, 0, 0))
                set_background(self.leds[self.led_counter+1], (200, 0, 0))
                self.led_counter += 1
            else:
                self.led_counter = 0
                set_background(self.leds[-1], (50, 0, 0))
                set_background(self.leds[self.led_counter], (200, 0, 0))

        # widgets may only be touched from the GUI thread (crashes on macOS otherwise)
        if wx.IsMainThread():
            set_leds(reset)
        else:
            wx.CallAfter(set_leds, reset)

    def send_thread_when_no_sync(self):
        """When sync is disabled, this thread sends the bpm showed in send display.\n
        This can either be an old live value or a tabbed in value.
        A more efficient way is needed.
        """
        """# time compensation over 4 beats to be more accurate
            beat_counter += 1
            if beat_counter == 1:
                prev = time.time() # time compensation
            elif beat_counter == 4:
                comp = (time.time() - prev) - ((60/self.send_bpm)*8)
                beat_counter = 0"""
        # trigger at least once set_osc
        prev_bpm = self.send_bpm
        self.send_bpm//=self.beat_divider
        #self.osc_client.send_osc(self.config['OSC']['BPM_ADRESS'], self.send_bpm, map_to_resolume=True)

        # send bpm only on change
        while True:
            prev_time = time()  # time compensation
            self.next_led()
            #self.osc_client.send_osc("/composition/tempocontroller/tempo", self.send_bpm, map_to_resolume=True)

            if prev_bpm != self.send_bpm:
                self.send_tempo(self.send_bpm)
                self.update_bpm_display(self.send_bpm, send_to="send", Blink=True) # send bpm to send display
                prev_bpm = self.send_bpm
                
            # efficient c based busy wating with instant return option
            if self.bpm_thread_wait_and_terminate.wait(60/self.send_bpm - (time()-prev_time)):
                if self.resync:
                    continue
                else:
                    return

    def close(self, event):  # save settings to ini and close down
        """Ask User if event can be vetoed (No force close event).
        """
        if self.running:
            if wx.MessageBox("Do you really want to close BPM Sync?",
                             "Please confirm",
                             wx.ICON_QUESTION | wx.YES_NO) != wx.YES:
                try:
                    event.Veto()
                except:
                    pass
                return

        # stop audio stream and the no-sync send thread so the process can exit
        self.running = False
        self.bar_runner.stop()
        self.bpm_thread_wait_and_terminate.set()
        self.uv_timer.Stop()
        if self.beatfinder:
            self.beatfinder.close()

        # create directory if it does not exist
        self.CONF_PATH.parent.mkdir(parents=True, exist_ok=True)

        # save config
        with open(self.CONF_PATH, 'w') as configfile:
            self.config.write(configfile)

        # close everything
        self.Destroy()

    def __del__(self):
        """stop all threads and close down
        """
        self.bpm_thread_wait_and_terminate.set()
        self.running = False
        self.sync = False
        self.uv_timer.Stop()
        self.peak_meter.Stop()

        if self.no_sync_send_thread.is_alive():
            self.no_sync_send_thread.join()

        if self.beatfinder:
            del self.beatfinder
        if self.osc_client:
            del self.osc_client


def main():
    app = wx.App(0)
    frame = Main_Frame(None)
    app.SetTopWindow(frame)
    frame.Show()
    app.MainLoop()


# debug and testing
if __name__ == '__main__':
    #import wx.lib.inspection
    # wx.lib.inspection.InspectionTool().Show()
    main()
