import os
import math
import threading
import tkinter as tk
import tkinter.filedialog as filedialog
from tkinter import messagebox
import speech_recognition as sr
import pyttsx3
import datetime
import webbrowser
import logging
import re
from queue import Queue, Empty
from typing import Optional, List
import random
import requests # <-- NEW: For Weather API
import urllib.parse # <-- NEW: For Email subject encoding


# --- LLM Integration Imports ---
try:
    # Try to import the new 'openai' v1.x.x library
    import openai # <-- Import the whole module
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    OPENAI_AVAILABLE = False
    print("OpenAI library not found. LLM features will be disabled.")
    print("Please run: pip install openai")
    
    # Create dummy classes if import fails so the rest of the code doesn't crash
    class OpenAI:
        pass
    # Create a dummy 'openai' module to hold dummy exceptions
    class DummyOpenAIModule:
        class AuthenticationError(Exception): pass
        class APIConnectionError(Exception): pass
        class NotFoundError(Exception): pass
    openai = DummyOpenAIModule()
# --- LLM Integration Imports ---

# Set up logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger('VoiceAssistant')

# =================================================================
# Global Constants & Configuration
# =================================================================
# --- NEW: Light/Dark Mode Themes ---
THEME_LIGHT = {
    'primary_bg': "#f0f2f5",    # Light Gray
    'secondary_bg': "#ffffff",  # White
    'accent_main': "#007aff",   # Vibrant Blue
    'accent_user': "#34c759",   # Vibrant Green
    'accent_speak': "#ff9500",  # Vibrant Orange
    'text_fg': "#0d0d0d",       # Near Black
    'error_fg': "#ff3b30",      # Vibrant Red
    'border_color': "#d1d1d6",  # Light Gray border
    'button_fg': "#ffffff"      # White text on buttons
}

THEME_DARK = {
    'primary_bg': "#1c1c1e",    # Near Black
    'secondary_bg': "#2c2c2e",  # Dark Gray
    'accent_main': "#0a84ff",   # Lighter Blue (for dark mode)
    'accent_user': "#30d158",   # Lighter Green
    'accent_speak': "#ff9f0a",  # Lighter Orange
    'text_fg': "#f2f2f7",       # Near White
    'error_fg': "#ff453a",      # Lighter Red
    'border_color': "#444446",  # Dark border
    'button_fg': "#ffffff"
}
# --- END Themes ---


# --- API Key Configuration ---
# Paste your API keys directly here.
# DO NOT share your code if you do this.
PLACEHOLDER_API_KEY = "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" # <-- Paste your OpenAI API key here
OPENWEATHER_API_KEY = "6f0f9af0779da1b1566b0ef931f2f61b" # <-- Paste your OpenWeatherMap API key here
# --- End API Key Configuration ---

DEFAULT_LLM_MODEL = "gpt-4o-mini"
AVAILABLE_LLM_MODELS = ["gpt-4o-mini", "gpt-3.5-turbo"]
LLM_MAX_TOKENS = 1024 # Was 150

# =================================================================
# Dedicated Thread for Reliable Speech (TTS)
# =================================================================
class SpeechThread(threading.Thread):
    """
    This thread handles all text-to-speech operations.
    It uses a queue to receive speech requests from the main thread,
    preventing the GUI from freezing during speech.
    """
    def __init__(self, app):
        super().__init__(daemon=True)
        self.app = app
        self.queue = Queue()
        self.running = True
        # --- NEW: Keep a reference to the *current* engine to stop it ---
        self.current_engine: Optional[pyttsx3.Engine] = None

    def run(self):
        """Main loop for the speech thread."""
        logger.info("Speech thread started.")
        
        while self.running:
            text, is_user_input = None, None
            try:
                # Blocks until a speech request is put in the queue
                text, is_user_input = self.queue.get(timeout=0.1)
                
                if text is None: # Exit signal
                    self.running = False
                    continue 

                self._process_speech(text, is_user_input)

            except Empty:
                continue
            except Exception as e:
                logger.error(f"Error in speech processing loop: {e}", exc_info=True)
            finally:
                if text is not None:
                    try:
                        self.queue.task_done()
                    except ValueError:
                        logger.warning("Speech thread: task_done() called inappropriately.")
        
        logger.info("Speech thread terminated.")


    def _process_speech(self, text: str, is_user_input: bool):
        """
        Handles the actual speaking of the text.
        Initializes a new engine *every time* but saves a reference.
        """
        
        # 1. Update GUI (must run on the main thread)
        prefix = "User" if is_user_input else "Assistant"
        self.app.root.after(0, self.app.update_status, f"{prefix}: {text[:50]}...", self.app.current_theme['text_fg'])
        if not is_user_input:
            self.app.root.after(0, self.app.append_assistant_transcript, text)

        # 2. Initialize and speak
        try:
            # --- Engine initialization ---
            self.current_engine = pyttsx3.init()
            self.current_engine.setProperty('rate', 160)
            self.current_engine.setProperty('volume', 1.0)

            # Find a voice
            voices = self.current_engine.getProperty('voices')
            if voices:
                preferred_names = ['david', 'zira', 'hazel', 'en-us']
                eng_voices = [v for v in voices if v.languages and 'en' in v.languages[0].lower()]
                preferred_voices = [v for v in eng_voices if any(name in v.name.lower() for name in preferred_names)]
                
                if preferred_voices:
                    self.current_engine.setProperty('voice', preferred_voices[0].id)
                elif eng_voices:
                    self.current_engine.setProperty('voice', eng_voices[0].id)
                elif voices:
                    self.current_engine.setProperty('voice', voices[0].id) 
            # --- End of init block ---

            self.app.root.after(0, self.app.start_animation, "speaking_assistant")
            self.current_engine.say(text)
            self.current_engine.runAndWait() 
            logger.info(f"Spoken: {text}")

        except Exception as e:
            logger.error(f"TTS playback or init failed: {e}", exc_info=True)
            self.app.root.after(0, self.app.update_status, "Error: TTS playback failed.", self.app.current_theme['error_fg'])
        finally:
            self.app.root.after(0, self.app.stop_animation)
            # --- NEW: Clear the reference ---
            if self.current_engine:
                self.current_engine.stop()
            self.current_engine = None

    def speak(self, text: str, is_user_input: bool = False):
        """Public method to queue text to be spoken."""
        if self.running:
            self.queue.put((text, is_user_input))
        else:
            logger.warning(f"Could not speak: {text} (Speech thread not running)")

    # --- NEW: Stop Speech Function ---
    def stop_current_speech(self):
        """Stops the currently speaking engine."""
        if self.current_engine:
            logger.info("Stop speech request received.")
            self.current_engine.stop()
            # Also clear the queue to prevent subsequent phrases
            with self.queue.mutex:
                self.queue.queue.clear()
            self.app.root.after(0, self.app.update_status, "Speech interrupted.")

    def stop_thread(self):
        """Sends an exit signal to the thread queue."""
        self.running = False
        self.queue.put((None, None))

# =================================================================
# Core Assistant Logic
# =================================================================
class AssistantCore:
    def __init__(self, app: 'AssistantApp'):
        self.app = app
        self.recognizer = sr.Recognizer()
        
        self.speech_thread = SpeechThread(app)
        
        self.llm_client = self._setup_llm_client()
        
        self.memory: Optional[str] = None

    def start_services(self):
        """Starts the speech thread. Called by the GUI after setup."""
        logger.info("Starting core services (Speech Thread)...")
        self.speech_thread.start()

    def _setup_llm_client(self):
        """Initializes the OpenAI client and checks for API key."""
        if not OPENAI_AVAILABLE:
            self.app.update_status("LLM Disabled: 'openai' library not found.", self.app.current_theme['error_fg'])
            return None
            
        api_key = PLACEHOLDER_API_KEY
        
        if not (api_key and api_key.startswith("sk-")):
            logger.warning("OPENAI_API_KEY not found or invalid in PLACEHOLDER_API_KEY. Must start with 'sk-'.")
            self.app.root.after(100, self.app.update_status, "LLM Disabled: Invalid or Missing OPENAI_API_KEY.", self.app.current_theme['error_fg'])
            return None
        try:
            logger.info("OpenAI API key found, initializing client.")
            return OpenAI(api_key=api_key)
        except Exception as e:
            logger.error(f"Failed to initialize OpenAI client: {e}")
            self.app.root.after(100, self.app.update_status, f"LLM Initialization Failed: {e}", self.app.current_theme['error_fg'])
            return None

    def speak(self, text: str, is_user_input: bool = False):
        self.speech_thread.speak(text, is_user_input)

    def listen(self, timeout: int = 6, phrase_time_limit: int = 8, retry_count: int = 2) -> str:
        """Listen on the microphone and return recognized text."""
        mic_idx = self.app.selected_mic_index.get()
        
        if mic_idx < 0:
            logger.error("No microphones found or selected.")
            self.app.update_status("Error: No microphone available.", self.app.current_theme['error_fg'])
            return ""
            
        try:
            mic_ctx = sr.Microphone(device_index=mic_idx)
        except (OSError, ValueError, IndexError) as e:
            logger.error(f"Failed to initialize microphone index {mic_idx}: {e}")
            self.app.update_status("Error: Selected microphone is unavailable.", self.app.current_theme['error_fg'])
            return ""

        attempts = 0
        while attempts <= retry_count:
            try:
                with mic_ctx as mic:
                    status_text = "Calibrating..." if attempts == 0 else f"Retrying listen... ({attempts+1}/{retry_count+1})"
                    self.app.update_status(status_text)
                    self.recognizer.adjust_for_ambient_noise(mic, duration=1.0)
                    
                    self.app.update_status("Listening now...")
                    self.app.start_animation("listening_user")
                    audio = self.recognizer.listen(mic, timeout=timeout, phrase_time_limit=phrase_time_limit)
                    self.app.stop_animation()
                    
                    if audio and audio.frame_data:
                        self.app.update_status("Processing speech...")
                        text = self.recognizer.recognize_google(audio)
                        
                        if text:
                            logger.info(f"Recognized: {text}")
                            self.app.append_user_transcript(text)
                            
                            accepted_phrases = ["Got it.", "Okay.", "Command accepted.", "On it."]
                            self.speak(random.choice(accepted_phrases), is_user_input=True)
                            return text

            except sr.WaitTimeoutError:
                self.app.update_status("No speech detected.", self.app.current_theme['error_fg'])
            except sr.UnknownValueError:
                self.app.update_status("Couldn't understand. Please speak clearly.", self.app.current_theme['error_fg'])
            except sr.RequestError as e:
                logger.error(f"SR service error: {e}")
                self.app.update_status("Speech service unavailable. Check internet.", self.app.current_theme['error_fg'])
                break 

            attempts += 1
            if attempts <= retry_count and self.app.is_listening:
                 self.speak("Trying to listen again.", is_user_input=True)

        self.app.stop_animation()
        return ""

    def _calculate_math_expression(self, cmd: str) -> Optional[str]:
        # ... (same as before)
        cmd = cmd.lower().replace("times", "*").replace("by", "/").replace("plus", "+").replace("minus", "-")
        match = re.search(r'(\d+\.?\d*)\s*([\+\-\*\/])\s*(\d+\.?\d*)', cmd)
        if match:
            try:
                num1 = float(match.group(1))
                op = match.group(2)
                num2 = float(match.group(3))
                result = None
                if op == '+': result = num1 + num2
                elif op == '-': result = num1 - num2
                elif op == '*': result = num1 * num2
                elif op == '/': 
                    if num2 == 0:
                        self.speak("Cannot divide by zero.")
                        return None
                    result = num1 / num2
                if result is not None:
                    return f"{result:g}"
            except Exception as e:
                logger.error(f"Math calculation failed: {e}")
                return None
        return None

    def _get_weather(self, city: str) -> str:
        # ... (same as before, but with new error formatting)
        if not OPENWEATHER_API_KEY:
            return "Weather service is not configured. The OpenWeather API key is missing."
        try:
            url = f"http://api.openweathermap.org/data/2.5/weather?q={city}&appid={OPENWEATHER_API_KEY}&units=metric"
            response = requests.get(url)
            response.raise_for_status() 
            data = response.json()
            if data.get("cod") == 200:
                main = data["main"]
                weather = data["weather"][0]
                temp = main["temp"]
                feels_like = main["feels_like"]
                description = weather["description"]
                return f"The weather in {city} is currently {description} with a temperature of {temp:.0f} degrees Celsius, and it feels like {feels_like:.0f}."
            else:
                return f"Sorry, I couldn't find the weather for {city}."
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 401:
                return "The OpenWeather API key is invalid. Please check the key in the code."
            elif e.response.status_code == 404:
                return f"I couldn't find the city {city}. Please check the spelling."
            else:
                return f"A web error occurred: {e}"
        except requests.exceptions.ConnectionError:
            return "I'm having trouble connecting to the weather service. Please check your internet connection."
        except Exception as e:
            logger.error(f"Weather check failed: {e}", exc_info=True)
            return "Sorry, I had an unexpected error trying to get the weather."

    def _set_reminder(self, reminder_text: str, delay_seconds: int):
        # ... (same as before)
        def show_reminder():
            logger.info(f"Reminder triggered: {reminder_text}")
            self.app.root.after(0, lambda: self.speak(f"Reminder: {reminder_text}"))
            self.app.root.after(0, lambda: messagebox.showinfo("Reminder!", reminder_text))
        try:
            timer = threading.Timer(delay_seconds, show_reminder)
            timer.daemon = True 
            timer.start()
            if delay_seconds < 60:
                response_text = f"Okay, I will remind you to '{reminder_text}' in {delay_seconds} seconds."
            else:
                minutes = delay_seconds // 60
                unit = "minute" if minutes == 1 else "minutes"
                response_text = f"Okay, I will remind you to '{reminder_text}' in {minutes} {unit}."
            self.app.append_transcript(f"Reminder set: '{reminder_text}' (in {delay_seconds}s)", "system_tag")
            self.speak(response_text)
        except Exception as e:
            logger.error(f"Failed to set reminder: {e}", exc_info=True)
            self.speak("Sorry, I had an error trying to set that reminder.")

    def _get_joke(self) -> str:
        # ... (same as before)
        try:
            url = "https://official-joke-api.appspot.com/random_joke"
            response = requests.get(url)
            response.raise_for_status() 
            data = response.json()
            setup = data.get("setup", "Hmm...")
            punchline = data.get("punchline", "I forgot the joke.")
            return f"{setup}... ... {punchline}"
        except requests.exceptions.HTTPError as e:
            logger.error(f"Joke API HTTPError: {e}", exc_info=True)
            return "I tried to think of a joke, but the API is down."
        except requests.exceptions.ConnectionError:
            return "I couldn't connect to the joke service. Check your internet."
        except Exception as e:
            logger.error(f"Joke API failed: {e}", exc_info=True)
            return "Sorry, I had an error trying to get a joke."

    def _get_llm_response(self, prompt: str, system_prompt_override: Optional[str] = None) -> str:
        # ... (same as before, but with new error formatting)
        if not self.llm_client:
            return "My advanced features are disabled. Please check the API key setting."
        if len(prompt.split()) < 3 and not system_prompt_override:
             return "Please tell me a full question or sentence."
        thinking_phrases = ["Hmm, let me think about that.","Okay, one sec.","Got it, just processing that now.","Interesting. Let me pull up some info on that."]
        self.speak(random.choice(thinking_phrases))
        try:
            model_to_use = self.app.llm_model_var.get()
            logger.info(f"Querying LLM ({model_to_use}) for prompt: {prompt[:30]}...")
            self.app.update_status("Querying advanced knowledge base...")
            system_message = system_prompt_override or "You are a conversational AI partner. Your goal is to talk freely and naturally, like a human. Be curious, have opinions (but remain helpful), and don't sound like a robot. Engage in conversation, ask follow-up questions, and provide responses in a fluid, natural-sounding way. You are not just a task-bot; you are a companion."
            response = self.llm_client.chat.completions.create(
                model=model_to_use, 
                messages=[
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=LLM_MAX_TOKENS,
                temperature=0.6
            )
            return response.choices[0].message.content.strip()
        except openai.AuthenticationError as e:
            logger.error(f"LLM AuthenticationError: {e}")
            return "My advanced brain says your API key is invalid or has expired. Please check it."
        except openai.APIConnectionError as e:
            logger.error(f"LLM APIConnectionError: {e}")
            return "I'm having trouble connecting to the network to use my advanced brain. Please check your internet."
        except openai.NotFoundError as e:
            logger.error(f"LLM NotFoundError: {e}")
            return f"It looks like the selected AI model, {model_to_use}, is not available for your account."
        except Exception as e:
            logger.error(f"LLM request failed: {e}", exc_info=True)
            return "I couldn't connect to my advanced brain. An unknown error occurred. (Check console for details)"

    def process_command(self, command: str) -> bool:
        # ... (same as before)
        if not command: return True
        cmd = command.lower().strip()
        if any(word in cmd for word in ["exit", "bye", "goodbye", "quit", "stop listening"]):
            self.speak("Goodbye! Shutting down assistant.", is_user_input=False)
            return False
        if "time" in cmd:
            current_time = datetime.datetime.now().strftime("%I:%M %p")
            self.speak(f"The current time is {current_time}")
            return True
        if "date" in cmd:
            current_date = datetime.datetime.now().strftime("%A, %B %d, %Y")
            self.speak(f"Today is {current_date}")
            return True
        if "search" in cmd or "look up" in cmd:
            search_terms = cmd.replace("search", "").replace("look up", "").replace("for", "").strip()
            if len(search_terms) > 3:
                self.speak(f"Okay, I am searching for: {search_terms}")
                llm_prompt = f"Please search for and provide a comprehensive summary of the following topic: '{search_terms}'. Treat this as a research request."
                response = self._get_llm_response(llm_prompt) 
                self.speak(response)
            else:
                self.speak("What specific term should I search for?")
            return True
        if "weather in" in cmd:
            match = re.search(r'weather in (.+)', cmd)
            if match:
                city = match.group(1).strip()
                if "remind me" in city:
                    city = city.split("remind me")[0].strip()
                if city:
                    weather_report = self._get_weather(city)
                    self.speak(weather_report)
                else:
                    self.speak("Weather in where? Please specify a city.")
            else:
                self.speak("Weather in where? Please specify a city.")
            return True
        if "send an email to" in cmd:
            email_address = ""
            subject = ""
            email_match = re.search(r'to ([\w\.-]+@[\w\.-]+\.\w+)', cmd)
            if email_match:
                email_address = email_match.group(1)
            subject_match = re.search(r'about (.+)', cmd)
            if subject_match:
                subject = subject_match.group(1).replace(f"to {email_address}", "").strip()
            if email_address:
                safe_subject = urllib.parse.quote(subject)
                mailto_url = f"mailto:{email_address}?subject={safe_subject}"
                webbrowser.open(mailto_url)
                self.speak(f"Okay, I'm opening your email client to send a message to {email_address} about {subject or 'your subject'}.")
            else:
                self.speak("I couldn't find an email address in your request. Please try again.")
            return True
        if "remind me to" in cmd:
            match = re.search(r'remind me to (.+) in (\d+) (seconds|second|minutes|minute)', cmd)
            if match:
                reminder_text = match.group(1).strip()
                number = int(match.group(2))
                unit = match.group(3)
                delay_seconds = number
                if 'minute' in unit:
                    delay_seconds = number * 60
                self._set_reminder(reminder_text, delay_seconds)
            else:
                self.speak("I can only set reminders with a format like: 'remind me to [task] in [number] seconds' or '...in [number] minutes'.")
            return True
        if any(phrase in cmd for phrase in ["what's the news", "headlines", "news today"]):
            webbrowser.open("https://news.google.com")
            self.speak("I've opened Google News for you to see the latest headlines.")
            return True
        if cmd.startswith("remember this") or cmd.startswith("remember that"):
            note = command.replace("remember this", "").replace("remember that", "").strip()
            if len(note) > 3:
                self.memory = note
                self.speak(f"Okay, I've saved the note: {note[:30]}...")
            else:
                self.speak("What is the full note you want me to remember?")
            return True
        if any(phrase in cmd for phrase in ["what did i ask you to remember", "what's my note", "read my note"]):
            if self.memory:
                self.speak(f"You asked me to remember: {self.memory}")
            else:
                self.speak("You haven't asked me to remember anything yet.")
            return True
        if any(phrase in cmd for phrase in ["clear memory", "forget my note", "forget that"]):
            if self.memory:
                self.memory = None
                self.speak("Okay, I've cleared your note from my memory.")
            else:
                self.speak("I don't have any note to forget.")
            return True
        if any(op in cmd for op in ["plus", "minus", "times", "divided by", "calculate", "what is", "+", "-", "*", "/"]):
            result_str = self._calculate_math_expression(command)
            if result_str is not None:
                self.speak(f"The result is {result_str}")
            elif any(word in cmd for word in ["calculate", "what is"]):
                self.speak("Sorry, I can only calculate simple, two-number expressions.")
            return True
        if "joke" in cmd or "funny" in cmd:
            joke = self._get_joke()
            self.speak(joke)
            return True
        if "tell me about" in cmd or "wikipedia" in cmd:
            topic = cmd.replace("tell me about", "").replace("wikipedia", "").strip()
            if len(topic) > 2:
                self.speak(f"Okay, one moment while I look up {topic}.")
                system_prompt = "You are a helpful research assistant. Provide a single, concise, one-paragraph summary of the user's topic, as if it were a Wikipedia introduction."
                response = self._get_llm_response(topic, system_prompt_override=system_prompt)
                self.speak(response)
            else:
                self.speak("What topic would you like me to tell you about?")
            return True
        if any(phrase in cmd for phrase in ["what can you do", "features", "help me"]):
            features_list = (
                "I can tell you the time and date, search the web, tell you about topics, get weather reports, and set in-session reminders. "
                "I can also tell you a joke, solve simple math, 'remember this' to save a note, and help you start an email. "
                "For anything else, just ask a question and I'll use my advanced knowledge base to explain it."
            )
            self.speak(features_list)
            return True
        response = self._get_llm_response(command)
        self.speak(response)
        return True

# =================================================================
# AssistantApp Class (Tkinter GUI)
# =================================================================
class AssistantApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("AI Voice Assistant")
        self.root.geometry("800x700") 
        self.root.minsize(600, 500) 
        self.root.resizable(True, True) 
        
        # --- NEW: Dark Mode State ---
        self.is_dark_mode = False
        self.current_theme = THEME_LIGHT
        # ---
        
        self.root.configure(bg=self.current_theme['primary_bg'])
        
        self.is_listening = False
        self.microphone_names = self._get_microphone_names()
        
        default_mic_index = 0 if self.microphone_names else -1
        self.selected_mic_index = tk.IntVar(value=default_mic_index) 
        
        self.llm_model_var = tk.StringVar(value=DEFAULT_LLM_MODEL)
        
        self._animation_frame = 0
        self.animation_id = None
        self.animation_state = "idle"

        self.is_fullscreen = False

        self.assistant = AssistantCore(self)
        
        self.setup_gui()
        
        self.assistant.start_services()
        
        self.root.protocol("WM_DELETE_WINDOW", self.exit_app)
        self.root.bind('<Return>', self.toggle_listening) 
        
        self.root.bind('<F11>', self.toggle_fullscreen)
        self.root.bind('<Escape>', self.exit_fullscreen)
        
        self.start_animation("idle") 

    # --- GUI Setup ---
    def setup_gui(self):
        # Use grid layout for better control
        self.root.grid_rowconfigure(0, weight=0) # Header
        self.root.grid_rowconfigure(1, weight=1) # Transcript
        self.root.grid_rowconfigure(2, weight=0) # Animation
        self.root.grid_rowconfigure(3, weight=0) # Status
        self.root.grid_rowconfigure(4, weight=0) # Controls
        self.root.grid_rowconfigure(5, weight=0) # Buttons
        self.root.grid_columnconfigure(0, weight=1)

        self.create_header(row=0)
        self.create_transcript_area(row=1)
        self.create_animation_canvas(row=2)
        self.create_status_area(row=3)
        self.create_controls_frame(row=4)
        self.create_action_buttons(row=5)
        
        if not self.microphone_names:
            self.update_status("CRITICAL: No microphones found. Listening disabled.", self.current_theme['error_fg'])
            self.start_button.config(text="No Mic Found", state=tk.DISABLED, bg=self.current_theme['secondary_bg'])
        
        # Apply initial theme just in case
        self._apply_theme()

    def create_header(self, row):
        # --- MODIFIED: Header with controls ---
        self.header_frame = tk.Frame(self.root, bg=self.current_theme['secondary_bg'],
                                     highlightbackground=self.current_theme['border_color'], highlightthickness=1)
        self.header_frame.grid(row=row, column=0, sticky="ew")
        
        self.header_frame.grid_columnconfigure(0, weight=1) # Title
        self.header_frame.grid_columnconfigure(1, weight=0) # Controls
        
        self.title_label = tk.Label(self.header_frame, text="AI Voice Assistant",
                                    bg=self.current_theme['secondary_bg'],
                                    fg=self.current_theme['text_fg'],
                                    font=("Segoe UI", 20, "bold"),
                                    pady=15, padx=20)
        self.title_label.grid(row=0, column=0, sticky="w")
        
        # --- NEW: Header Controls Frame ---
        self.header_controls_frame = tk.Frame(self.header_frame, bg=self.current_theme['secondary_bg'])
        self.header_controls_frame.grid(row=0, column=1, sticky="e", padx=20)
        
        btn_style = {
            'bg': self.current_theme['secondary_bg'], 
            'fg': self.current_theme['accent_main'], 
            'activebackground': self.current_theme['primary_bg'],
            'activeforeground': self.current_theme['accent_main'],
            'bd': 1, 
            'relief': tk.SOLID, 
            'font': ("Segoe UI", 9, "bold"),
            'padx': 8,
            'pady': 2
        }

        self.clear_button = tk.Button(self.header_controls_frame, text="Clear", command=self.clear_transcript, **btn_style)
        self.clear_button.pack(side=tk.LEFT, padx=5)

        self.save_button = tk.Button(self.header_controls_frame, text="Save", command=self.save_transcript, **btn_style)
        self.save_button.pack(side=tk.LEFT, padx=10)
        
        # --- NEW: Dark Mode Toggle Button ---
        self.dark_mode_button = tk.Button(self.header_controls_frame, text="🌙",
                                          command=self.toggle_dark_mode,
                                          bg=self.current_theme['secondary_bg'],
                                          fg=self.current_theme['text_fg'],
                                          activebackground=self.current_theme['primary_bg'],
                                          activeforeground=self.current_theme['text_fg'],
                                          font=("Segoe UI", 12),
                                          width=3, bd=1, relief=tk.SOLID)
        self.dark_mode_button.pack(side=tk.LEFT)


    def create_transcript_area(self, row):
        main_frame = tk.Frame(self.root, bg=self.current_theme['primary_bg'])
        main_frame.grid(row=row, column=0, sticky="nsew", padx=20, pady=15)
        main_frame.grid_rowconfigure(1, weight=1)
        main_frame.grid_columnconfigure(0, weight=1)
        
        # --- MODIFIED: Removed buttons from this frame ---
        transcript_header = tk.Frame(main_frame, bg=self.current_theme['primary_bg'])
        transcript_header.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        transcript_header.grid_columnconfigure(0, weight=1)
        
        self.transcript_label = tk.Label(transcript_header, text="Conversation History", 
                                         bg=self.current_theme['primary_bg'], fg=self.current_theme['text_fg'], 
                                         font=("Segoe UI", 11, "bold"))
        self.transcript_label.grid(row=0, column=0, sticky="w")
        
        # btn_frame = tk.Frame(transcript_header, bg=self.current_theme['primary_bg']) <- REMOVED
        # btn_frame.grid(row=0, column=1, sticky="e") <- REMOVED
        # ... (Clear and Save buttons are now in header)

        # Transcript Text Area
        self.transcript = tk.Text(main_frame, height=12,
                                  bg=self.current_theme['secondary_bg'],
                                  fg=self.current_theme['text_fg'],
                                  font=("Consolas", 11), 
                                  borderwidth=1,
                                  relief=tk.SOLID,
                                  highlightbackground=self.current_theme['border_color'],
                                  highlightthickness=1,
                                  wrap=tk.WORD,
                                  padx=10, pady=10)
        self.transcript.grid(row=1, column=0, sticky="nsew")

        # Configure tags for coloring
        self.transcript.tag_configure('user_tag', foreground=self.current_theme['accent_user'], font=("Consolas", 11, "bold"))
        self.transcript.tag_configure('assistant_tag', foreground=self.current_theme['text_fg'], font=("Consolas", 11))
        self.transcript.tag_configure('system_tag', foreground=self.current_theme['accent_main'], font=("Consolas", 10, "italic"))

        self.append_transcript("Ready. Press 'Start' or ENTER to begin.", "system_tag")
        self.append_transcript("UI Updated: Added Dark Mode Toggle (🌙) and Stop Speech button.", "system_tag")
        self.transcript.config(state=tk.DISABLED)

    def create_animation_canvas(self, row):
        self.animation_canvas = tk.Canvas(self.root,
                                          width=300, height=80,
                                          bg=self.current_theme['primary_bg'],
                                          highlightthickness=0)
        self.animation_canvas.grid(row=row, column=0, pady=10)
        
        self.wave_bars: List[int] = []
        num_bars = 15
        bar_width = 10
        spacing = 5
        start_x = (300 - (num_bars * (bar_width + spacing))) / 2
        for i in range(num_bars):
            x0 = start_x + i * (bar_width + spacing)
            self.wave_bars.append(self.animation_canvas.create_rectangle(
                x0, 40, x0 + bar_width, 40, 
                fill=self.current_theme['border_color'], width=0 
            ))

    def create_status_area(self, row):
        self.status_label = tk.Label(self.root,
                                     text="Status: Initializing...",
                                     bg=self.current_theme['primary_bg'],
                                     fg=self.current_theme['text_fg'],
                                     font=("Segoe UI", 11, "italic"))
        self.status_label.grid(row=row, column=0, pady=5)

    def create_controls_frame(self, row):
        self.controls_frame = tk.Frame(self.root, bg=self.current_theme['primary_bg'])
        self.controls_frame.grid(row=row, column=0, sticky="ew", padx=20, pady=10)
        self.controls_frame.grid_columnconfigure(1, weight=1) 
        
        # --- Mic Controls ---
        self.mic_label = tk.Label(self.controls_frame, text="Microphone:",
                                  bg=self.current_theme['primary_bg'],
                                  fg=self.current_theme['text_fg'], font=("Segoe UI", 10, "bold"))
        self.mic_label.grid(row=0, column=0, padx=(0, 10), sticky="w")
        
        if self.microphone_names:
            mic_options = {i: name for i, name in enumerate(self.microphone_names)}
            display_names = [f"({i}) {name[:40]}..." if len(name) > 40 else f"({i}) {name}" for i, name in mic_options.items()]
            default_display = display_names[self.selected_mic_index.get()]
        else:
            display_names = ["No Microphones Found"]
            default_display = display_names[0]

        self.mic_var = tk.StringVar(self.controls_frame, value=default_display)
        
        # --- MODIFIED: OptionMenu Styling ---
        self.mic_menu = tk.OptionMenu(self.controls_frame, self.mic_var, *display_names, command=self.update_assistant_mic)
        self.mic_menu.config(bg=self.current_theme['secondary_bg'], fg=self.current_theme['text_fg'], 
                             bd=1, relief=tk.SOLID, font=("Segoe UI", 9), highlightthickness=0, width=50,
                             activebackground=self.current_theme['primary_bg'], 
                             activeforeground=self.current_theme['text_fg'],
                             indicatoron=0) # Modern look
        self.mic_menu_menu = self.root.nametowidget(self.mic_menu.menuname) # Get the menu widget
        self.mic_menu_menu.config(bg=self.current_theme['secondary_bg'], fg=self.current_theme['text_fg'], bd=0)
        self.mic_menu.grid(row=0, column=1, sticky="ew")
        
        if not self.microphone_names:
            self.mic_menu.config(state=tk.DISABLED)

        # --- LLM Model Selection ---
        self.llm_label = tk.Label(self.controls_frame, text="AI Model:",
                                  bg=self.current_theme['primary_bg'],
                                  fg=self.current_theme['text_fg'], font=("Segoe UI", 10, "bold"))
        self.llm_label.grid(row=1, column=0, padx=(0, 10), pady=(10, 0), sticky="w")
        
        self.llm_menu = tk.OptionMenu(self.controls_frame, self.llm_model_var, *AVAILABLE_LLM_MODELS)
        self.llm_menu.config(bg=self.current_theme['secondary_bg'], fg=self.current_theme['text_fg'], 
                             bd=1, relief=tk.SOLID, font=("Segoe UI", 9), highlightthickness=0,
                             activebackground=self.current_theme['primary_bg'], 
                             activeforeground=self.current_theme['text_fg'],
                             indicatoron=0) # Modern look
        self.llm_menu_menu = self.root.nametowidget(self.llm_menu.menuname) # Get the menu widget
        self.llm_menu_menu.config(bg=self.current_theme['secondary_bg'], fg=self.current_theme['text_fg'], bd=0)
        self.llm_menu.grid(row=1, column=1, sticky="ew", pady=(10, 0))

        # --- Test Voice Button ---
        self.test_voice_button = tk.Button(self.controls_frame, text="Test Voice",
                                           command=self.test_tts,
                                           bg=self.current_theme['accent_main'],
                                           fg=self.current_theme['button_fg'],
                                           activebackground=self.current_theme['accent_speak'],
                                           activeforeground=self.current_theme['button_fg'],
                                           bd=0, relief=tk.FLAT, font=("Segoe UI", 10, "bold"),
                                           pady=8)
        self.test_voice_button.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(15, 0))


    def create_action_buttons(self, row):
        # --- MODIFIED: Button layout with Stop Speech ---
        btn_frame = tk.Frame(self.root, bg=self.current_theme['primary_bg'])
        btn_frame.grid(row=row, column=0, pady=20)
        
        # Configure grid for centered buttons
        btn_frame.grid_columnconfigure(0, weight=1)
        btn_frame.grid_columnconfigure(1, weight=1)
        btn_frame.grid_columnconfigure(2, weight=1)
        btn_frame.grid_columnconfigure(3, weight=1) # For Exit button
        
        btn_style_main = {
            'font': ("Segoe UI", 12, "bold"),
            'padx': 20, 'pady': 10, 'bd': 0, 'relief': tk.FLAT, 'width': 15
        }

        self.start_button = tk.Button(btn_frame, text="Start Listening",
                                      command=self.toggle_listening,
                                      bg=self.current_theme['accent_main'],
                                      fg=self.current_theme['button_fg'],
                                      activebackground=self.current_theme['accent_speak'],
                                      activeforeground=self.current_theme['button_fg'],
                                      **btn_style_main)
        self.start_button.grid(row=0, column=0, padx=5)
        
        # --- NEW: Stop Speech Button ---
        self.stop_speech_button = tk.Button(btn_frame, text="Stop Speech",
                                            command=self.assistant.speech_thread.stop_current_speech,
                                            bg=self.current_theme['accent_speak'],
                                            fg=self.current_theme['button_fg'],
                                            activebackground=self.current_theme['accent_main'],
                                            activeforeground=self.current_theme['button_fg'],
                                            **btn_style_main)
        self.stop_speech_button.grid(row=0, column=1, padx=5)
        
        self.exit_button = tk.Button(btn_frame, text="Exit",
                                     command=self.exit_app,
                                     bg=self.current_theme['error_fg'],
                                     fg=self.current_theme['button_fg'],
                                     activebackground=self.current_theme['secondary_bg'],
                                     activeforeground=self.current_theme['error_fg'],
                                     **btn_style_main)
        self.exit_button.grid(row=0, column=2, padx=5)

    # --- Microphone Handling ---
    def _get_microphone_names(self) -> list:
        # ... (same as before)
        try:
            return sr.Microphone.list_microphone_names()
        except Exception as e:
            logger.error(f"Failed to list microphones: {e}")
            return []

    def update_assistant_mic(self, selection_display: str):
        # ... (same as before)
        match = re.match(r'\((\d+)\)', selection_display)
        if match:
            mic_idx = int(match.group(1))
            if mic_idx < len(self.microphone_names):
                self.selected_mic_index.set(mic_idx)
                logger.info(f"Microphone set to index {mic_idx}")
                self.update_status(f"Microphone changed to: {self.microphone_names[mic_idx][:30]}...")
            else:
                 self.update_status(f"Error: Invalid index selected.", self.current_theme['error_fg'])

    # --- Transcript & Status ---
    def append_transcript(self, text: str, tag: str):
        # ... (same as before, but with bold tag config)
        def _append():
            try:
                self.transcript.config(state=tk.NORMAL)
                self.transcript.insert(tk.END, f"{text}\n\n", tag) 
                if tag != 'system_tag':
                    prefix = "You: " if tag == 'user_tag' else "Assistant: "
                    self.transcript.insert(tk.END + f"-{len(text)+3}c", prefix, (tag, "bold_tag"))
                self.transcript.see(tk.END)
                self.transcript.config(state=tk.DISABLED)
            except Exception as e:
                logger.error(f"Transcript update failed: {e}")
        self.transcript.tag_configure("bold_tag", font=("Consolas", 11, "bold"))
        self.root.after(0, _append)

    def append_user_transcript(self, text: str):
        self.append_transcript(text, "user_tag")

    def append_assistant_transcript(self, text: str):
        self.append_transcript(text, "assistant_tag")
    
    def update_status(self, message: str, color: str = None):
        """Thread-safe status update."""
        # --- MODIFIED: Use theme color by default ---
        final_color = color or self.current_theme['text_fg']
        def _update():
            if hasattr(self, 'status_label'): 
                self.status_label.config(text=f"Status: {message}", fg=final_color)
            else:
                logger.warning(f"update_status called before status_label was created: {message}")
        
        if hasattr(self, 'root') and self.root.winfo_exists():
            self.root.after(0, _update)

    def clear_transcript(self):
        # ... (same as before)
        self.transcript.config(state=tk.NORMAL)
        self.transcript.delete(1.0, tk.END)
        self.append_transcript("Transcript cleared.", "system_tag")
        self.transcript.config(state=tk.DISABLED)
        self.update_status("Transcript cleared")

    def save_transcript(self):
        # ... (same as before)
        file_path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text files", "*.txt")],
            title="Save Transcript",
            initialfile=f"transcript_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        )
        if file_path:
            try:
                content = self.transcript.get("1.0", tk.END).strip()
                with open(file_path, 'w', encoding='utf-8') as f:
                    f.write(content)
                self.update_status(f"Transcript saved successfully.")
            except Exception as e:
                messagebox.showerror("Save Error", f"Failed to save transcript: {e}")
                self.update_status("Error saving transcript.", self.current_theme['error_fg'])

    def test_tts(self):
        # ... (same as before)
        test_text = "Hello, I am your voice assistant. My voice is working properly."
        self.update_status("Testing voice output...")
        self.assistant.speak(test_text)


    # --- Listening Loop Control ---
    def toggle_listening(self, *args):
        # ... (same as before)
        if not self.microphone_names:
            return
        if not self.is_listening:
            self.start_listening()
        else:
            self.stop_listening()

    def start_listening(self):
        # ... (same as before, but with theme colors)
        self.is_listening = True
        self.start_button.config(text="Stop Listening", bg=self.current_theme['error_fg'], 
                                 activebackground=self.current_theme['secondary_bg'])
        self.update_status("Starting background listener...")
        
        def listen_thread_loop():
            self.assistant.speak("Assistant activated. What can I do for you?")
            while self.is_listening:
                text = self.assistant.listen()
                if text and self.is_listening:
                    if not self.assistant.process_command(text):
                        self.root.after(0, self.exit_app) 
                        break
                elif not text and self.is_listening:
                    self.assistant.speak("Are you still there? Please speak again or press stop.")
            
            if not self.is_listening:
                self.root.after(0, self.stop_listening) 

        threading.Thread(target=listen_thread_loop, daemon=True).start()

    def stop_listening(self):
        # ... (same as before, but with theme colors)
        self.is_listening = False
        self.start_button.config(text="Start Listening", bg=self.current_theme['accent_main'], 
                                 activebackground=self.current_theme['accent_speak'])
        self.update_status("Assistant stopped.", self.current_theme['text_fg'])
        self.stop_animation()

    # --- Animation ---
    def start_animation(self, state: str):
        # ... (same as before)
        self.animation_state = state
        if not self.animation_id:
            self._run_animation()

    def stop_animation(self):
        # ... (same as before)
        self.animation_state = "idle"

    # --- Fullscreen Methods ---
    def toggle_fullscreen(self, event=None):
        # ... (same as before)
        self.is_fullscreen = not self.is_fullscreen
        self.root.attributes('-fullscreen', self.is_fullscreen)

    def exit_fullscreen(self, event=None):
        # ... (same as before)
        if self.is_fullscreen:
            self.is_fullscreen = False
            self.root.attributes('-fullscreen', False)

    def _run_animation(self):
        # --- MODIFIED: Uses theme colors ---
        center_y = 40
        max_height = 35
        base_height = 2
        
        if self.animation_state == "listening_user":
            color = self.current_theme['accent_user']
            delay = 50
        elif self.animation_state == "speaking_assistant":
            color = self.current_theme['accent_speak']
            delay = 40
        else: # idle
            color = self.current_theme['border_color']
            delay = 500 
        
        for i, bar in enumerate(self.wave_bars):
            if self.animation_state == "idle":
                height = base_height
            else:
                sin_val = math.sin(self._animation_frame * 0.2 + i * 0.5)
                if self.animation_state == "speaking_assistant":
                    height = base_height + (sin_val + 1) / 2 * (max_height - 10) + random.uniform(0, 10)
                else: 
                    height = base_height + (sin_val + 1) / 2 * max_height

            y0 = center_y - height / 2
            y1 = center_y + height / 2
            
            if self.animation_canvas.winfo_exists():
                self.animation_canvas.coords(bar, self.animation_canvas.coords(bar)[0], y0, self.animation_canvas.coords(bar)[2], y1)
                self.animation_canvas.itemconfig(bar, fill=color)
            else:
                self.animation_id = None
                return
        
        self._animation_frame += 1
        
        self.animation_id = self.root.after(delay, self._run_animation)


    # --- NEW: Dark Mode Toggle and Theme Application ---
    def toggle_dark_mode(self):
        """Switches the UI between light and dark mode."""
        self.is_dark_mode = not self.is_dark_mode
        if self.is_dark_mode:
            self.current_theme = THEME_DARK
            self.dark_mode_button.config(text="☀️") # Sun icon
        else:
            self.current_theme = THEME_LIGHT
            self.dark_mode_button.config(text="🌙") # Moon icon
        
        self._apply_theme()

    def _apply_theme(self):
        """Applies the self.current_theme to all UI elements."""
        theme = self.current_theme
        
        # Root window
        self.root.config(bg=theme['primary_bg'])
        
        # Header
        self.header_frame.config(bg=theme['secondary_bg'], highlightbackground=theme['border_color'])
        self.title_label.config(bg=theme['secondary_bg'], fg=theme['text_fg'])
        self.header_controls_frame.config(bg=theme['secondary_bg'])
        
        # Header buttons
        btn_style = {
            'bg': theme['secondary_bg'], 
            'fg': theme['accent_main'], 
            'activebackground': theme['primary_bg'],
            'activeforeground': theme['accent_main'],
            'bd': 1, 'relief': tk.SOLID
        }
        self.clear_button.config(**btn_style)
        self.save_button.config(**btn_style)
        self.dark_mode_button.config(bg=theme['secondary_bg'], fg=theme['text_fg'],
                                     activebackground=theme['primary_bg'],
                                     activeforeground=theme['text_fg'])
        
        # Transcript area
        self.transcript.master.config(bg=theme['primary_bg']) # main_frame
        self.transcript_label.master.config(bg=theme['primary_bg']) # transcript_header
        self.transcript_label.config(bg=theme['primary_bg'], fg=theme['text_fg'])
        self.transcript.config(bg=theme['secondary_bg'], fg=theme['text_fg'],
                               highlightbackground=theme['border_color'])
        
        # Transcript tags
        self.transcript.tag_configure('user_tag', foreground=theme['accent_user'])
        self.transcript.tag_configure('assistant_tag', foreground=theme['text_fg'])
        self.transcript.tag_configure('system_tag', foreground=theme['accent_main'])
        
        # Animation canvas
        self.animation_canvas.config(bg=theme['primary_bg'])
        
        # Status label
        self.status_label.config(bg=theme['primary_bg'], fg=theme['text_fg'])
        
        # Controls frame
        self.controls_frame.config(bg=theme['primary_bg'])
        self.mic_label.config(bg=theme['primary_bg'], fg=theme['text_fg'])
        self.llm_label.config(bg=theme['primary_bg'], fg=theme['text_fg'])
        
        # Option Menus
        self.mic_menu.config(bg=theme['secondary_bg'], fg=theme['text_fg'],
                             activebackground=theme['primary_bg'], 
                             activeforeground=theme['text_fg'])
        self.mic_menu_menu.config(bg=theme['secondary_bg'], fg=theme['text_fg'])
        
        self.llm_menu.config(bg=theme['secondary_bg'], fg=theme['text_fg'],
                             activebackground=theme['primary_bg'], 
                             activeforeground=theme['text_fg'])
        self.llm_menu_menu.config(bg=theme['secondary_bg'], fg=theme['text_fg'])
        
        # Test Voice Button
        self.test_voice_button.config(bg=theme['accent_main'], fg=theme['button_fg'],
                                      activebackground=theme['accent_speak'],
                                      activeforeground=theme['button_fg'])
        
        # Action Buttons
        self.start_button.master.config(bg=theme['primary_bg']) # btn_frame
        
        # Update start button based on state *and* theme
        if self.is_listening:
            self.start_button.config(text="Stop Listening", bg=theme['error_fg'], 
                                     activebackground=theme['secondary_bg'])
        else:
            self.start_button.config(text="Start Listening", bg=theme['accent_main'], 
                                     activebackground=theme['accent_speak'])
        self.start_button.config(fg=theme['button_fg'], activeforeground=theme['button_fg'])
        
        self.stop_speech_button.config(bg=theme['accent_speak'], fg=theme['button_fg'],
                                       activebackground=theme['accent_main'],
                                       activeforeground=theme['button_fg'])
        
        self.exit_button.config(bg=theme['error_fg'], fg=theme['button_fg'],
                                activebackground=theme['secondary_bg'],
                                activeforeground=theme['error_fg'])


    # --- Application Lifecycle ---
    def exit_app(self):
        # ... (same as before)
        self.is_listening = False
        if hasattr(self, 'assistant') and self.assistant.speech_thread:
            self.assistant.speech_thread.stop_thread()
        
        if self.animation_id:
            self.root.after_cancel(self.animation_id)
            
        self.root.quit()

    def run(self):
        # ... (same as before)
        self.root.mainloop()

if __name__ == "__main__":
    if not OPENAI_AVAILABLE:
        # ... (same as before)
        print("-" * 50)
        print("WARNING: 'openai' not found.")
        print("Please run: pip install openai")
        print("LLM features will be disabled.")
        print("You will also need to paste your OPENAI_API_KEY")
        print("into the 'PLACEHOLDER_API_KEY' variable in the script.")
        print("-" * 50)
    
    try:
        import requests
    except ImportError:
        # ... (same as before)
        print("WARNING: 'requests' library not found.")
        print("Please run: pip install requests")
        print("Weather features will be disabled.")
        print("-" * 50)

    try:
        app = AssistantApp()
        app.run()
    except Exception as e:
        logger.critical(f"Fatal Application Error: {e}", exc_info=True)
        messagebox.showerror("Fatal Error", f"A critical error occurred and the application must close:\n\n{e}")

