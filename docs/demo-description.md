# Demo video description (paste into YouTube)

Copy everything between the lines. It describes the app, not a particular cut of the video, so it stays true
whichever demo is uploaded. Add chapters only once the final video is up (timestamps from that cut).

---

Andaaz: mom never measures. Andaaz turns her cooking video into a recipe you can scale, follow and cook live.

▶ GitHub: https://github.com/ananttheacharya/andaaz
▶ Try it (Android APK, v1.0.5): https://github.com/ananttheacharya/andaaz/releases/tag/v1.0.5

Mom props up her phone and cooks the way she always does, talking in Hindi, Hinglish or English, or she pastes a YouTube, Instagram or recipe-website link. Andaaz writes the recipe: ingredients with real amounts, steps with times and heat, and the colour the food should reach. If something is unclear, it asks her up to three short questions, which she answers by voice.

Family far from home open the recipe, scale it to any number of people, watch or listen to Mom's own recording, and cook in live mode. The phone's camera checks the bowl's fill line and the pan's colour on the device, and the steps are read aloud.

Recipes are private by default. Mom can share a recipe link; family can open it, create an account, and cook from the same recipe.

Live cooking talks back through Gemini Live (native audio) on the server, while the camera checks run on the phone. Nova 2 Sonic isn't available in the Sydney region this account is limited to; if the cloud voice can't be reached, the app falls back to on-device speech.

How it's built (AWS Sydney, ap-southeast-2):
• Android app: Kotlin and Jetpack Compose, CameraX + OpenCV on the device
• Sign-in: Amazon Cognito (sign up with an email code)
• API: FastAPI (Python) on Amazon EC2, media in Amazon S3
• Speech: Sarvam Saaras v3 for Hindi/English code-mixed speech
• Recipe writing: Amazon Nova 2 Lite on Amazon Bedrock (text only, checked against Mom's own words)
• Voice: Amazon Polly (Kajal) reads the steps and questions; Gemini Live is the live cooking companion
Optional, not required for the deployed demo path: a SageMaker Whisper endpoint.

Team:
• Parth Sharma: team lead, Android app, demo and video
• Prapti Patra: the core idea, live camera checks
• Anant Acharya: capture pipeline, contracts, integration
• Madhav Bansal: AWS, speech and voice

Built for Bharat Builds: Winter Hacks (WeMakeDevs × AWS), December 2026.

#Andaaz #AWS #AmazonBedrock #AmazonNova #Cognito #Polly #SarvamAI #AndroidDev

---

Key terms for anyone checking the captions: Andaaz, Sarvam Saaras, Cognito, Polly, Bedrock, Nova.
