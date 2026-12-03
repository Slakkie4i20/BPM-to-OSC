import sys
import numpy as np
import pyaudio
from collections import deque
from aubio import tempo


#local
import osc_client


IS_MAC = sys.platform == "darwin"
METER_FLOOR_DB = -72  # dBFS shown as an empty meter on macOS (built-in mics sit around -63 dBFS RMS)


def db_to_meter(db: float) -> float:
    """Maps dBFS (METER_FLOOR_DB..0) to the peak meter range 0..100"""
    return max(0.0, db - METER_FLOOR_DB) * 100 / -METER_FLOOR_DB



class BeatPrinter:
    def __init__(self):
        self.state: int = 0
        self.spinner = "▚▞"

    def print_bpm(self, bpm: float) -> None:
        print(f"{self.spinner[self.state]}\t{bpm:.1f} BPM")

        self.state = (self.state + 1) % len(self.spinner)


class BeatDetector:

    def __init__(self, client: osc_client.OSCclient, audio_device_index: int = None, parent=None, buf_size: int = 128):
        # arguments
        self.client = client  # OSC client
        self.audio_device_index = audio_device_index  # None = system default input
        self.parent = parent  # MainFrame
        self.buf_size: int = buf_size  # buffer size

        # variables
        self.blink = 0  # blinking state flag
        self.bpm = 128
        self.beat_counter = 0 # for live beat divider
        self.level_reset = None  # Timer for resetting level
        self.level_queue = deque(maxlen=20)  # RMS Level queue
        self.p: pyaudio.PyAudio = pyaudio.PyAudio()

        # use the device's native rate (Windows MME reports 44100, most Mac inputs run at 48000)
        if self.audio_device_index is None:
            self.device_info = self.p.get_default_input_device_info()
        else:
            self.device_info = self.p.get_device_info_by_index(self.audio_device_index)
        self.SAMPLERATE: int = int(self.device_info['defaultSampleRate'])
        self.tempo = tempo("default", self.buf_size * 2, self.buf_size, self.SAMPLERATE)

        # Callback to GUI
        if self.parent is not None:
            self.stream: pyaudio.Stream = self.p.open(
                format=pyaudio.paFloat32,
                channels=1,
                rate=self.SAMPLERATE,
                input=True,
                input_device_index=self.audio_device_index,
                frames_per_buffer=self.buf_size,
                stream_callback=self._GUI_callback
            )

        # Callback to Console (standalone)
        else:
            self.stream: pyaudio.Stream = self.p.open(
                format=pyaudio.paFloat32,
                channels=1,
                rate=self.SAMPLERATE,
                input=True,
                input_device_index=self.audio_device_index,
                frames_per_buffer=self.buf_size,
                stream_callback=self._STANDALONE_callback
            )
            # init output class
            self.spinner = BeatPrinter()


    def _GUI_callback(self, in_data, frame_count, time_info, status):
        """Callback for pyaudio stream\n
        Calculates BPM and sends them to the GUI\n
        Calculates RMS Level into variable self.level to fetch by PeakMeter\n
        Args:
            in_data (array): data from pyaudio stream
            frame_count (int): number of frames in in_data
            time_info (): time info from pyaudio stream
            status (): status from pyaudio stream\n
        Returns:
            None, paContinue: Tells pyaudio to continue streaming
        """

        signal = np.frombuffer(in_data, dtype=np.float32)
        beat = self.tempo(signal)

        # Calculate RMS Level for every frame and add it to a circular buffer
        rms = np.sqrt(signal.dot(signal)/signal.size)
        if IS_MAC:
            # logarithmic, so quiet inputs still move the meter
            self.level_queue.append(int(db_to_meter(20 * np.log10(rms + 1e-12))))
        else:
            self.level_queue.append(int(rms * 200))  # 9,0ms
        """alternative RMS functions:
        # cur = np.sqrt((signal*signal).sum()/(1.*len(signal)))*10000 #10,1ms
        #self.level = np.sqrt(signal.dot(signal)/signal.size) * 10000  # 9,0ms
        # cur = np.sqrt(np.mean(np.square(signal))) * 10000 #23,5ms
        # cur = np.max(np.abs(signal))*10000 #12,0ms"""
        
        # if beat is detected
        if beat[0]:
            
            self.beat_counter += 1
            # extract bpm (raw for the tempo lock, rounded for LIVE and the range check)
            raw_bpm = self.tempo.get_bpm()
            self.bpm = round(raw_bpm)

            if self.bpm > 20 and self.bpm < 200 and self.parent.running:
                if self.parent.sync:

                    # SEND to osc and BOTH display if sync is on. LIVE shows the raw tempo, SEND and
                    # Resolume get it through the tempo lock (false readings in breakdowns held back)
                    send = self.parent.filter_tempo(raw_bpm)
                    self.parent.send_bpm = send

                    self.parent.update_bpm_display(self.bpm, send_to="live", Blink=True)
                    
                    if self.parent.beat_divider == 1:
                        self.parent.send_tempo(send)
                        
                        self.parent.update_bpm_display(send, send_to="send", Blink=True) # send bpm to send display
                        
                        self.parent.next_led()

                    
                    elif (self.beat_counter + 1) % self.parent.beat_divider == 0:
                        self.parent.send_tempo(send // self.parent.beat_divider)
                        
                        self.parent.update_bpm_display(send // self.parent.beat_divider, send_to="send", Blink=True) # send bpm to send display
                        
                        self.parent.next_led()

                        
                    # BLINK resync button to beat when syncing (tap thread taking over when no sync)
                    #self.parent.button_resync.BackgroundColour = (220, 220, 220) if self.blink else self.parent.bg_grey
                    #self.blink = not self.blink
                    

                else:
                    # SEND only to LIVE display if sync is off
                    self.parent.update_bpm_display(self.bpm, send_to="live", Blink=False)
                    
            if self.beat_counter == 4:
                self.beat_counter = 0

        # terminate stream if running is stopped
        return (None, pyaudio.paContinue) if self.parent.running else (None, pyaudio.paComplete)

    def _STANDALONE_callback(self, in_data, frame_count, time_info, status):
        signal = np.frombuffer(in_data, dtype=np.float32)
        beat = self.tempo(signal)
        if beat[0]:
            self.spinner.print_bpm(self.tempo.get_bpm())
        return None, pyaudio.paContinue  # Tell pyAudio to continue

    def resync_bar(self):
        """Send resync command to Resolume"""
        self.client.send_osc(self.parent.config['OSC']['RESYNC_BAR_ADRESS'], 1)

    def close(self):
        """Close pyaudio stream and terminate pyaudio (safe to call more than once)
        """
        if self.p is None:
            return
        if self.level_reset is not None:
            self.level_reset.cancel()
        self.stream.close()
        self.p.terminate()
        self.p = None

    def __del__(self):
        self.close()

if __name__ == "__main__":
    import os
    import signal
    import time

    client = osc_client.OSCclient("127.0.0.1", 7000)
    bd = BeatDetector(client, buf_size=128)
    print(f"Listening on '{bd.device_info['name']}' @ {bd.SAMPLERATE} Hz")
    try:
        # Audio processing happens in separate thread, so put this thread to sleep
        if os.name == 'nt':  # Windows is not able to pause the main thread :(
            while True:
                time.sleep(1)
        else:
            signal.pause()
    except:
        # print(sum(bd.timings)/len(bd.timings))
        pass
