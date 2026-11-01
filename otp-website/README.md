# Phone Number Verification (OTP Demo)

A small standalone website for Fahad's Blockchain-based Voting System
project. It does one thing only:

1. You enter a phone number.
2. A 6-digit code is sent to **that** number by SMS.
3. You enter the code → the number is verified.

There is no login and no NADRA check in this demo. (In the final
project, the same flow will use the number registered in the NADRA
record.)

## Rules

- 6-digit code
- Code expires in **5 minutes**
- Max **3 attempts** — after that the code is cancelled and you must
  request a new one
- One active code per number — a new request replaces the old code
- Pakistani mobile numbers only (`03001234567`, `923001234567` or
  `+923001234567`)

## How to run

Double-click **`start.bat`** in this folder, then open
**http://127.0.0.1:5001** in your browser.

Without any setup the site runs in **DEMO MODE**: everything works,
but no real SMS is sent — the code is shown on screen in a yellow
demo box so you can test the full flow.

## How to connect real SMS (textbee)

SMS is sent through [textbee.dev](https://textbee.dev), which turns
an Android phone into an SMS gateway — free, no SIM hardware needed.

1. Create a free account at **textbee.dev** and sign in.
2. On your Android phone, install the **textbee app** and sign in
   with the same account, so the phone is registered as a gateway
   device. Keep the phone on, with internet and the SIM active.
3. In the textbee dashboard, note your **API key** and the phone's
   **device ID**.
4. In this folder, copy `.env.example` to a new file named `.env`
   and paste the two values in:

   ```
   TEXTBEE_API_KEY=your-api-key
   TEXTBEE_DEVICE_ID=your-device-id
   ```

5. Restart the site (close it and double-click `start.bat` again).
   From now on the codes are sent as real SMS to the number the
   user enters, and nothing is shown on screen.
