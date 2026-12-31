# Audio output

A successful TTS capture writes the reconstructed MP3 here:

`elevenlabs-play.mp3`

The workflow only creates this file after it receives a successful response from ElevenLabs containing `audio_base64` chunks. An authorization or account-access error is recorded in `../screenshots/latest.json` instead; no placeholder MP3 is created.
