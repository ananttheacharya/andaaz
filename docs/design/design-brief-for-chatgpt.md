# Design brief: Andaaz, the mom's-side app

*(Paste everything below this line into ChatGPT, and attach the 5 screenshots from `current-screens/`.)*

---

You are the lead product designer at a top design studio. I'm hiring you to completely redesign the look and feel of a mobile app called **Andaaz**: both its sides, the mother's (who records) and the learner's (who cooks from her recipe). You have **full creative freedom**: palette, typography, layout, iconography, illustration, motion ideas, even the shape of the main controls. The only things you can't change are the **product rules** in section 3.

**What I want from you:** rendered images (mockups) of the app screens, not code. Please don't write any code, Figma instructions or CSS. Show me what the app would look like, as realistic, high-fidelity phone screenshots.

## 1. What Andaaz is

Indian family recipes live in mothers' and grandmothers' hands, not on paper. They cook by *andaaz*, a Hindi word for "by feel, by estimate": "thoda sa adrak", "ek katori cheeni", "jab tak rang na badle".

Andaaz lets a mother cook as she always does while her phone records. The app (with AI on the backend) turns that recording into a precise recipe that her children, living far away, can follow. The children see measured quantities and timings. **The mother only ever sees her own words.**

There are two sides:
- **Mom's side (this brief):** she records, answers a few spoken questions, and sees her recipes. This is the app you're designing.
- **Learner's side:** the children cooking from the recipe. Also part of this brief (section 7). Same app family, different person and different needs.

## 2. Mom's side: who the user is

- An Indian mother or grandmother, roughly 50–75 years old.
- Uses WhatsApp and YouTube comfortably, but **doesn't like typing**, and is wary of apps that feel "technical".
- Reads Hindi first. English is the second app language. **Design every screen in Hindi (Devanagari)**, and show one or two screens in English as well.
- Uses the phone **in a kitchen**: bright light or a dim kitchen, often wet or oily hands, the phone propped against a wall 1–2 metres away. So: huge touch targets, very high contrast, text readable at arm's length.
- She should feel that this app is **hers**: warm, respectful, proud of her cooking. Not a tool her son installed, not a "senior mode" with patronising giant buttons.

## 3. Mom's side: product rules (fixed, don't break these)

1. **She only records and talks.** No typing anywhere, no keyboards, no forms.
2. **No settings, no units, no "ml", no grams, no editing** on her side. Account and language are set up by her child.
3. **No progress bars or processing status.** After she saves, she just sees "Saved". No "AI is analysing…".
4. **The level indicator before recording is only a guide.** It shows whether the phone is level, but the Start button always works.
5. Questions are **spoken aloud** by the app in her language; she answers by **holding a mic button and talking**, or by tapping a picture or a big choice.
6. Ingredients on her recipe card are shown **in her own words** ("aadhi katori cheeni"), never converted to measurements.

## 4. Mom's side: screens to design (the full flow)

1. **Home.** Her recipes (cover photo of the finished dish, dish name, and a gentle marker if there are "2 quick questions" waiting). One main action: **Record a recipe**. Two secondary ways in: **Choose a video** (one she already shot with the camera app) and **Paste a link** (a YouTube or Instagram video, or a recipe website). Also show the **empty state** for a first-time user.
2. **Heads-up tips (3 cards, before recording):** "Place the phone" facing the stove so the pan and hands are in view; "Keep it level and still" with a **live level indicator** (a guide only); "Talk as you cook".
3. **Recording.** Full-screen live camera of the stove, a timer, pause, and **Done**. A live sign that her voice is being heard (a waveform or sound meter). Sometimes the app asks a spoken question mid-recording, like "Ye aapne kitna daala?" ("How much did you add?"). Show that moment too.
4. **"Finished cooking?"** confirmation (Yes, finished / Keep recording).
5. **What is this dish?** Answered by voice (hold to talk).
6. **How many people is this for?** By voice, or tap 1–2 / 3–4 / 5–6 / More.
7. **Take a photo of the finished dish.** Camera view, shutter, Skip.
8. **Saved.** A warm closing moment: "We'll write up the recipe. If anything is unclear, we'll ask you."
9. **Paste a link.** One big **Paste** button; shows the link once pasted; Next.
10. **Follow-up question** (arrives later as a notification, "2 quick questions about your halwa"): a big still frame from her video, the question spoken and shown in text, hold-to-talk, or tap one of 2–4 photos ("Which bowl was this?"). Show "Question 1 of 2".
11. **Recipe card.** Cover photo, dish name, "For 3–4 people", a big **Read aloud** button (the app reads the recipe to her), ingredients in her words, steps (each with a photo from her video), and a quiet "Something is wrong" option (she says what's wrong by voice).
12. **Permission screen:** "Andaaz needs the camera and microphone to record your cooking." with Allow.

## 5. What the current app looks like, and why I'm unhappy

I've attached 5 screenshots of the current build. It works, but it looks **generic and AI-made**: cream background, brown text, stacks of identical rounded beige buttons, default Roboto font, no personality. Don't iterate on it. Start fresh.

## 6. Inspiration (take the spirit, don't copy)

- **Dolby On** and **Apple Voice Memos:** a calm, confident recording experience; one iconic record control; a live sound meter; almost no chrome.
- **Google Recorder (Pixel):** her words appearing on screen as she speaks.
- **Kitchen Stories, Tasty, Mela:** photo-first recipes; step-by-step mode with one step per screen in big type; clean ingredient lists without a box around every line.
- Indian visual culture if you want it: steel *katoris*, brass, turmeric, the *tawa*, hand-written recipe diaries, block-print textiles. Use it with taste, not as clip-art.

**Avoid:** cream + terracotta "AI default" palettes, identical rounded cards everywhere, tiny grey text, gradients for decoration, emoji, stock-photo smiling grannies, anything that looks like a banking or "senior" app.

## 7. The learner's side (receiving end)

### Who the user is
- Her son or daughter, roughly 20–35, living away from home (hostel, another city, abroad). Comfortable with apps, English-first, reads Hindi or Hinglish too.
- Cooks rarely and nervously. They want the dish to taste **exactly like mom's**, and want help in the moment, not a wall of text.
- The phone sits on the counter, propped up, facing the stove while they cook.

### What's different from mom's side
- **Precise quantities appear here:** grams, ml, minutes, heat level. They're also converted into **the learner's own utensils**: "¾ of your blue katori", "2 of your steel spoons".
- **Mom is still present:** her own words ("aadhi katori cheeni"), short clips of her hands doing each step, and her voice. The emotional core is "cooking with mom".
- It can be denser and more "app-like" than mom's side, but it must still work at arm's length with messy hands.

### Screens to design
1. **Family recipes (home):** recipes from mom (and other family members), each with the finished-dish photo, cooking time and who made it. A banner when a new recipe from mom arrives.
2. **Invite mom:** the learner sets up mom's app for her (language, a shareable invite link, or phone number). This is where all of mom's "settings" live.
3. **Recipe, classic mode:** cover photo, "Mom's masala chai", a **servings changer** (quantities rescale), ingredients showing **both** the precise amount and mom's words, and steps each with a short clip of mom's hands, an expected duration, and "done when" cues ("until the colour turns light brown", with a colour swatch from her pan).
4. **Teach me your bowls:** the learner points the camera at their katori or spoon, and the app measures it, so quantities become "fill your bowl ¾". Show a camera view with an outline around the bowl and the measured result.
5. **Live mode, cooking:** full-screen camera of the learner's stove, with overlays: current step and a progress indicator, a fill-level guide over the bowl ("add till here"), and a timer. Mom's reference frame is shown small in a corner ("this is how it should look").
6. **Live mode, a correction moment:** the app spoke up because something is off ("That looks like too much salt. Mom used about half of that.") with mom's clip of that moment and a clear next action. It must feel like a gentle, kind nudge, not an error.
7. **Live mode, doneness check:** side-by-side of the learner's pan and mom's pan at "done", with a colour match ("almost there, 1 more minute").
8. **Ask a question by voice** mid-cooking ("Can I use jaggery instead of sugar?"), with the answer shown and spoken.
9. **Finished:** a photo of their dish next to mom's finished photo, and a way to send it to mom ("Show mom").



## 8. What to deliver

1. **Three clearly different design directions.** Give each a name, a one-paragraph idea, a palette (with hex codes), and the typefaces. The typefaces must support Devanagari well; name real fonts such as Mukta, Baloo 2, Tiro Devanagari, Hind or Noto Sans Devanagari, or others you prefer.
2. **For each direction, render at least these screens** as realistic phone screenshots (portrait, about 1080×2400, a modern Android phone, status bar included). From mom's side: **Home, Recording, Follow-up question, Recipe card.** From the learner's side: **Recipe (classic mode), Live mode cooking, Live correction moment.** Both sides should clearly belong to one product family, each tuned to its person.
3. Then I'll pick one direction. **For that one, render all 12 of mom's screens** from section 4 (in Hindi, plus Home and Recipe card in English) **and all 9 learner screens** from section 7 (in English, with mom's quotes in Hinglish or Hindi).
4. Use **realistic content:** Indian dishes (masala chai, aloo paratha, moong dal halwa, rajma), real-looking food photos and kitchen camera views, real Hindi text (for example "आपकी रेसिपी", "रेसिपी रिकॉर्ड करें", "ये आपने कितना डाला?", "एक कप पानी", "थोड़ा सा अदरक", "डेढ़ चम्मच चीनी"). No lorem ipsum.
5. For every image, add 2–3 lines on **why** you made the key choices: what makes it readable from 1.5 m away, and what makes it feel like hers.
6. Keep Hindi text in the images **short and correctly spelled**. If image generation garbles Devanagari, say so, and list the exact intended text under the image.

Start with the three directions (step 1 and 2). Ask me before you go on to step 3.
