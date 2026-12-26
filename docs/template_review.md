# Template review

Every message the bot sends a customer is one of these templates. This sheet is for a native Hindi
speaker and a native Tamil speaker to read before real customers get them (docs/plan.md, Phase 9).
Made by `python -m scripts.template_sheet` from `src/templates/`. Do not edit it by hand: change the
template, then run the script again.

For each template, please check that it:
- reads naturally and politely, as a delivery company would write to a customer;
- says the same as the English, with nothing added or left out;
- never promises a refund, a discount or free delivery.

Words in `{braces}` are filled in by the app, such as `{days}` with "tomorrow or Thu 24 Dec". Keep them
as they are. Write a better wording under any template that needs one. Hinglish is Hindi in Latin
letters, as people type it on their phones.

| Language | Reviewer | Date | Result |
|---|---|---|---|
| Hindi and Hinglish | | | Not reviewed yet |
| Tamil | | | Not reviewed yet |

## Templates

### `greet`

- **English:** Hi,
- **Hindi:** नमस्ते,
- **Tamil:** வணக்கம்,
- **Hinglish:** Namaste,

### `greet_name`

- **English:** Hi {name},
- **Hindi:** नमस्ते {name},
- **Tamil:** வணக்கம் {name},
- **Hinglish:** Namaste {name},

### `open_not_reachable`

- **English:** {greeting} this is Dellivery, about your {brand} order. Our courier could not reach you today. When should we come again? We can come {days}, in the morning, afternoon or evening.
- **Hindi:** {greeting} यह संदेश Dellivery से है, आपके {brand} ऑर्डर के बारे में। आज हमारा कूरियर आपसे संपर्क नहीं कर पाया। हम दोबारा कब आएँ? हम इन दिनों आ सकते हैं: {days}। समय: सुबह, दोपहर या शाम।
- **Tamil:** {greeting} இது Dellivery-யின் செய்தி, உங்கள் {brand} ஆர்டர் பற்றி. இன்று எங்கள் கூரியரால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. நாங்கள் மீண்டும் எப்போது வரலாம்? வரக்கூடிய நாட்கள்: {days}. நேரம்: காலை, மதியம் அல்லது மாலை.
- **Hinglish:** {greeting} Dellivery se message, aapke {brand} order ke baare mein. Aaj hamara courier aapse contact nahi kar paaya. Hum dobara kab aayein? Hum in dinon aa sakte hain: {days}. Time: subah, dopahar ya shaam.

### `open_later`

- **English:** {greeting} this is Dellivery, about your {brand} order. You asked us to come later. Which day and time suit you? We can come {days}, in the morning, afternoon or evening.
- **Hindi:** {greeting} यह संदेश Dellivery से है, आपके {brand} ऑर्डर के बारे में। आपने बाद में आने को कहा था। कौन सा दिन और समय ठीक रहेगा? हम इन दिनों आ सकते हैं: {days}। समय: सुबह, दोपहर या शाम।
- **Tamil:** {greeting} இது Dellivery-யின் செய்தி, உங்கள் {brand} ஆர்டர் பற்றி. பிறகு வரச் சொன்னீர்கள். எந்த நாளும் நேரமும் உங்களுக்கு வசதி? வரக்கூடிய நாட்கள்: {days}. நேரம்: காலை, மதியம் அல்லது மாலை.
- **Hinglish:** {greeting} Dellivery se message, aapke {brand} order ke baare mein. Aapne baad mein aane ko kaha tha. Kaunsa din aur time theek rahega? Hum in dinon aa sakte hain: {days}. Time: subah, dopahar ya shaam.

### `open_address`

- **English:** {greeting} this is Dellivery, about your {brand} order. Our courier could not find your address. Please send your full address: house or flat number and street, a landmark, and the pincode.
- **Hindi:** {greeting} यह संदेश Dellivery से है, आपके {brand} ऑर्डर के बारे में। हमारा कूरियर आपका पता नहीं ढूँढ पाया। कृपया अपना पूरा पता भेजें: मकान या फ्लैट नंबर और गली, कोई लैंडमार्क, और पिनकोड।
- **Tamil:** {greeting} இது Dellivery-யின் செய்தி, உங்கள் {brand} ஆர்டர் பற்றி. எங்கள் கூரியரால் உங்கள் முகவரியைக் கண்டுபிடிக்க முடியவில்லை. உங்கள் முழு முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃபிளாட் எண் மற்றும் தெரு, ஒரு அடையாளம் (landmark), மற்றும் பின்கோடு.
- **Hinglish:** {greeting} Dellivery se message, aapke {brand} order ke baare mein. Hamara courier aapka address nahi dhoondh paaya. Please apna poora address bhejiye: ghar ya flat number aur gali, ek landmark, aur pincode.

### `open_cod`

- **English:** {greeting} this is Dellivery, about your {brand} order of ₹{amount}, cash on delivery. Would you like to pay online instead? Or tell us a day to come again with cash.
- **Hindi:** {greeting} यह संदेश Dellivery से है, आपके {brand} ऑर्डर के बारे में, ₹{amount} कैश ऑन डिलीवरी। क्या आप ऑनलाइन भुगतान करना चाहेंगे? या बताइए कि हम किस दिन कैश के लिए दोबारा आएँ।
- **Tamil:** {greeting} இது Dellivery-யின் செய்தி, உங்கள் {brand} ஆர்டர் பற்றி, ₹{amount} கேஷ் ஆன் டெலிவரி. ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா? அல்லது பணத்துடன் மீண்டும் எந்த நாள் வரலாம் என்று சொல்லுங்கள்.
- **Hinglish:** {greeting} Dellivery se message, aapke {brand} order ke baare mein, ₹{amount} cash on delivery. Kya aap online pay karna chahenge? Ya bataiye kis din cash ke saath dobara aayein.

### `open_refused`

- **English:** {greeting} this is Dellivery, about your {brand} order. It was not accepted at the door. Do you still want it? We can deliver it again, or return it to the seller.
- **Hindi:** {greeting} यह संदेश Dellivery से है, आपके {brand} ऑर्डर के बारे में। डिलीवरी के समय ऑर्डर नहीं लिया गया। क्या आपको अब भी यह ऑर्डर चाहिए? हम इसे दोबारा डिलीवर कर सकते हैं, या विक्रेता को वापस भेज सकते हैं।
- **Tamil:** {greeting} இது Dellivery-யின் செய்தி, உங்கள் {brand} ஆர்டர் பற்றி. டெலிவரியின் போது ஆர்டர் பெறப்படவில்லை. இந்த ஆர்டர் இன்னும் வேண்டுமா? நாங்கள் மீண்டும் டெலிவரி செய்யலாம், அல்லது விற்பனையாளருக்குத் திருப்பி அனுப்பலாம்.
- **Hinglish:** {greeting} Dellivery se message, aapke {brand} order ke baare mein. Delivery ke time order liya nahi gaya. Kya aapko abhi bhi yeh order chahiye? Hum ise dobara deliver kar sakte hain, ya seller ko wapas bhej sakte hain.

### `open_cod_cash`

- **English:** {greeting} this is Dellivery, about your {brand} order of ₹{amount}, cash on delivery. When should we come again with the cash? We can come {days}, in the morning, afternoon or evening.
- **Hindi:** {greeting} यह संदेश Dellivery से है, आपके {brand} ऑर्डर के बारे में, ₹{amount} कैश ऑन डिलीवरी। हम कैश के लिए दोबारा कब आएँ? हम इन दिनों आ सकते हैं: {days}। समय: सुबह, दोपहर या शाम।
- **Tamil:** {greeting} இது Dellivery-யின் செய்தி, உங்கள் {brand} ஆர்டர் பற்றி, ₹{amount} கேஷ் ஆன் டெலிவரி. பணத்துடன் நாங்கள் மீண்டும் எப்போது வரலாம்? வரக்கூடிய நாட்கள்: {days}. நேரம்: காலை, மதியம் அல்லது மாலை.
- **Hinglish:** {greeting} Dellivery se message, aapke {brand} order ke baare mein, ₹{amount} cash on delivery. Hum cash ke liye dobara kab aayein? Hum in dinon aa sakte hain: {days}. Time: subah, dopahar ya shaam.

### `ask_day_slot`

- **English:** Which day and time suit you? We can come {days}, in the morning, afternoon or evening.
- **Hindi:** कौन सा दिन और समय ठीक रहेगा? हम इन दिनों आ सकते हैं: {days}। समय: सुबह, दोपहर या शाम।
- **Tamil:** எந்த நாளும் நேரமும் உங்களுக்கு வசதி? வரக்கூடிய நாட்கள்: {days}. நேரம்: காலை, மதியம் அல்லது மாலை.
- **Hinglish:** Kaunsa din aur time theek rahega? Hum in dinon aa sakte hain: {days}. Time: subah, dopahar ya shaam.

### `ask_day`

- **English:** Which day? We can come {days}.
- **Hindi:** कौन सा दिन? हम इन दिनों आ सकते हैं: {days}।
- **Tamil:** எந்த நாள்? வரக்கூடிய நாட்கள்: {days}.
- **Hinglish:** Kaunsa din? Hum in dinon aa sakte hain: {days}.

### `ask_slot`

- **English:** What time on {date}: {slots}?
- **Hindi:** {date} को किस समय: {slots}?
- **Tamil:** {date} அன்று எந்த நேரம்: {slots}?
- **Hinglish:** {date} ko kis time: {slots}?

### `ask_address`

- **English:** Please send your full address: house or flat number and street, a landmark, and the pincode.
- **Hindi:** कृपया अपना पूरा पता भेजें: मकान या फ्लैट नंबर और गली, कोई लैंडमार्क, और पिनकोड।
- **Tamil:** உங்கள் முழு முகவரியை அனுப்புங்கள்: வீடு அல்லது ஃபிளாட் எண் மற்றும் தெரு, ஒரு அடையாளம் (landmark), மற்றும் பின்கோடு.
- **Hinglish:** Please apna poora address bhejiye: ghar ya flat number aur gali, ek landmark, aur pincode.

### `ask_line1`

- **English:** Please send your house or flat number and street.
- **Hindi:** कृपया अपना मकान या फ्लैट नंबर और गली भेजें।
- **Tamil:** உங்கள் வீடு அல்லது ஃபிளாட் எண் மற்றும் தெருவை அனுப்புங்கள்.
- **Hinglish:** Please apna ghar ya flat number aur gali bhejiye.

### `ask_landmark`

- **English:** Please send a landmark near your home, such as a shop, temple or school. If there is none, reply NO.
- **Hindi:** कृपया अपने घर के पास का कोई लैंडमार्क भेजें, जैसे कोई दुकान, मंदिर या स्कूल। अगर कोई नहीं है, तो 'नहीं' लिखें।
- **Tamil:** உங்கள் வீட்டின் அருகில் உள்ள ஒரு அடையாளத்தை அனுப்புங்கள், உதாரணமாக ஒரு கடை, கோயில் அல்லது பள்ளி. எதுவும் இல்லையென்றால் 'இல்லை' என்று பதில் அனுப்புங்கள்.
- **Hinglish:** Please ghar ke paas ka ek landmark bhejiye, jaise koi dukaan, mandir ya school. Agar koi nahi hai, to NO likhiye.

### `ask_pincode`

- **English:** Please send your 6-digit pincode.
- **Hindi:** कृपया अपना 6 अंकों का पिनकोड भेजें।
- **Tamil:** உங்கள் 6 இலக்க பின்கோடை அனுப்புங்கள்.
- **Hinglish:** Please apna 6 digit ka pincode bhejiye.

### `ask_choice_cod`

- **English:** Would you like to pay online instead? Or tell us a day to come again with cash.
- **Hindi:** क्या आप ऑनलाइन भुगतान करना चाहेंगे? या बताइए कि हम किस दिन कैश के लिए दोबारा आएँ।
- **Tamil:** ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா? அல்லது பணத்துடன் மீண்டும் எந்த நாள் வரலாம் என்று சொல்லுங்கள்.
- **Hinglish:** Kya aap online pay karna chahenge? Ya bataiye kis din cash ke saath dobara aayein.

### `ask_choice_refused`

- **English:** Do you still want the order? We can deliver it again, or return it to the seller.
- **Hindi:** क्या आपको अब भी यह ऑर्डर चाहिए? हम इसे दोबारा डिलीवर कर सकते हैं, या विक्रेता को वापस भेज सकते हैं।
- **Tamil:** இந்த ஆர்டர் இன்னும் வேண்டுமா? நாங்கள் மீண்டும் டெலிவரி செய்யலாம், அல்லது விற்பனையாளருக்குத் திருப்பி அனுப்பலாம்.
- **Hinglish:** Kya aapko abhi bhi yeh order chahiye? Hum ise dobara deliver kar sakte hain, ya seller ko wapas bhej sakte hain.

### `ask_change`

- **English:** What should we change?
- **Hindi:** क्या बदलना है?
- **Tamil:** எதை மாற்ற வேண்டும்?
- **Hinglish:** Kya badalna hai?

### `day_sunday`

- **English:** Sorry, we do not deliver on Sundays.
- **Hindi:** माफ़ कीजिए, रविवार को डिलीवरी नहीं होती।
- **Tamil:** மன்னிக்கவும், ஞாயிற்றுக்கிழமை டெலிவரி இல்லை.
- **Hinglish:** Sorry, Sunday ko delivery nahi hoti.

### `day_too_far`

- **English:** Sorry, we can book only up to 3 days ahead.
- **Hindi:** माफ़ कीजिए, हम सिर्फ़ 3 दिन आगे तक बुक कर सकते हैं।
- **Tamil:** மன்னிக்கவும், 3 நாட்கள் வரை மட்டுமே முன்பதிவு செய்ய முடியும்.
- **Hinglish:** Sorry, hum sirf 3 din aage tak book kar sakte hain.

### `day_past`

- **English:** Sorry, that day has passed.
- **Hindi:** माफ़ कीजिए, वह दिन निकल चुका है।
- **Tamil:** மன்னிக்கவும், அந்த நாள் கடந்துவிட்டது.
- **Hinglish:** Sorry, woh din nikal chuka hai.

### `day_refused`

- **English:** Sorry, that day cannot be booked.
- **Hindi:** माफ़ कीजिए, उस दिन की बुकिंग नहीं हो सकती।
- **Tamil:** மன்னிக்கவும், அந்த நாளில் முன்பதிவு செய்ய முடியாது.
- **Hinglish:** Sorry, us din ki booking nahi ho sakti.

### `slot_passed`

- **English:** Sorry, {slot} today is no longer available.
- **Hindi:** माफ़ कीजिए, आज {slot} का समय निकल चुका है।
- **Tamil:** மன்னிக்கவும், இன்று {slot} நேரம் கடந்துவிட்டது.
- **Hinglish:** Sorry, aaj {slot} ka time nikal chuka hai.

### `no_slot_left`

- **English:** Sorry, there are no more delivery slots today.
- **Hindi:** माफ़ कीजिए, आज के लिए कोई डिलीवरी स्लॉट नहीं बचा।
- **Tamil:** மன்னிக்கவும், இன்று வேறு டெலிவரி நேரம் இல்லை.
- **Hinglish:** Sorry, aaj ke liye aur koi delivery slot nahi bacha.

### `bad_pincode`

- **English:** {pincode} is not a valid pincode. A pincode has 6 digits and does not start with 0.
- **Hindi:** {pincode} सही पिनकोड नहीं है। पिनकोड में 6 अंक होते हैं और वह 0 से शुरू नहीं होता।
- **Tamil:** {pincode} சரியான பின்கோடு அல்ல. பின்கோடில் 6 இலக்கங்கள் இருக்கும், அது 0-இல் தொடங்காது.
- **Hinglish:** {pincode} sahi pincode nahi hai. Pincode mein 6 digit hote hain aur woh 0 se shuru nahi hota.

### `not_serviceable`

- **English:** Sorry, we do not deliver to pincode {pincode}. Please check it and send the right one.
- **Hindi:** माफ़ कीजिए, पिनकोड {pincode} पर हम डिलीवरी नहीं करते। कृपया जाँचकर सही पिनकोड भेजें।
- **Tamil:** மன்னிக்கவும், {pincode} பின்கோடுக்கு நாங்கள் டெலிவரி செய்வதில்லை. சரிபார்த்து சரியான பின்கோடை அனுப்புங்கள்.
- **Hinglish:** Sorry, pincode {pincode} par hum delivery nahi karte. Please check karke sahi pincode bhejiye.

### `confirm_intro`

- **English:** Please confirm:
- **Hindi:** कृपया पुष्टि करें:
- **Tamil:** தயவுசெய்து உறுதிப்படுத்துங்கள்:
- **Hinglish:** Please confirm kijiye:

### `item_address`

- **English:** New address: {line1}, near {landmark}, pincode {pincode}
- **Hindi:** नया पता: {line1}, {landmark} के पास, पिनकोड {pincode}
- **Tamil:** புதிய முகவரி: {line1}, {landmark} அருகில், பின்கோடு {pincode}
- **Hinglish:** Naya address: {line1}, {landmark} ke paas, pincode {pincode}

### `item_address_no_landmark`

- **English:** New address: {line1}, pincode {pincode}
- **Hindi:** नया पता: {line1}, पिनकोड {pincode}
- **Tamil:** புதிய முகவரி: {line1}, பின்கோடு {pincode}
- **Hinglish:** Naya address: {line1}, pincode {pincode}

### `item_prepaid`

- **English:** Pay online instead of cash
- **Hindi:** कैश की जगह ऑनलाइन भुगतान
- **Tamil:** பணத்திற்குப் பதிலாக ஆன்லைன் கட்டணம்
- **Hinglish:** Cash ki jagah online payment

### `item_reattempt`

- **English:** Delivery: {date}, {slot}
- **Hindi:** डिलीवरी: {date}, {slot}
- **Tamil:** டெலிவரி: {date}, {slot}
- **Hinglish:** Delivery: {date}, {slot}

### `item_rto`

- **English:** Return the order to the seller
- **Hindi:** ऑर्डर विक्रेता को वापस भेजना
- **Tamil:** ஆர்டரை விற்பனையாளருக்குத் திருப்பி அனுப்புதல்
- **Hinglish:** Order seller ko wapas bhejna

### `confirm_ask`

- **English:** Reply YES to confirm, or tell us what to change.
- **Hindi:** सही है तो 'हाँ' लिखें, या बताएँ कि क्या बदलना है।
- **Tamil:** சரி என்றால் 'ஆம்' என்று பதில் அனுப்புங்கள், அல்லது எதை மாற்ற வேண்டும் என்று சொல்லுங்கள்.
- **Hinglish:** Sahi hai to HAAN likhiye, ya bataiye kya badalna hai.

### `done_address`

- **English:** Your address is updated.
- **Hindi:** आपका पता अपडेट हो गया है।
- **Tamil:** உங்கள் முகவரி புதுப்பிக்கப்பட்டது.
- **Hinglish:** Aapka address update ho gaya hai.

### `done_prepaid`

- **English:** Your order is now set to online payment. The payment link will be sent to you.
- **Hindi:** आपका ऑर्डर अब ऑनलाइन भुगतान पर है। भुगतान का लिंक आपको भेजा जाएगा।
- **Tamil:** உங்கள் ஆர்டர் இப்போது ஆன்லைன் கட்டணத்திற்கு மாற்றப்பட்டது. கட்டண இணைப்பு உங்களுக்கு அனுப்பப்படும்.
- **Hinglish:** Aapka order ab online payment par hai. Payment link aapko bheja jaayega.

### `done_reattempt`

- **English:** Your delivery is booked for {date}, {slot}.
- **Hindi:** आपकी डिलीवरी {date}, {slot} के लिए बुक हो गई है।
- **Tamil:** உங்கள் டெலிவரி {date}, {slot} நேரத்திற்குப் பதிவு செய்யப்பட்டது.
- **Hinglish:** Aapki delivery {date}, {slot} ke liye book ho gayi hai.

### `done_rto`

- **English:** Okay. We will return the order to the seller.
- **Hindi:** ठीक है। हम ऑर्डर विक्रेता को वापस भेज देंगे।
- **Tamil:** சரி. ஆர்டரை விற்பனையாளருக்குத் திருப்பி அனுப்புவோம்.
- **Hinglish:** Theek hai. Hum order seller ko wapas bhej denge.

### `done_ack`

- **English:** You are all set. Thank you!
- **Hindi:** सब तय हो गया है। धन्यवाद!
- **Tamil:** எல்லாம் தயார். நன்றி!
- **Hinglish:** Sab set hai. Dhanyavaad!

### `pending`

- **English:** Thank you. Our team will confirm this shortly.
- **Hindi:** धन्यवाद। हमारी टीम जल्द ही इसकी पुष्टि करेगी।
- **Tamil:** நன்றி. எங்கள் குழு விரைவில் இதை உறுதிப்படுத்தும்.
- **Hinglish:** Dhanyavaad. Hamari team jaldi hi ise confirm karegi.

### `still_pending`

- **English:** We are still confirming this. Our team will update you shortly.
- **Hindi:** हम अभी इसकी पुष्टि कर रहे हैं। हमारी टीम जल्द ही आपको बताएगी।
- **Tamil:** நாங்கள் இன்னும் இதை உறுதிப்படுத்திக் கொண்டிருக்கிறோம். எங்கள் குழு விரைவில் தெரிவிக்கும்.
- **Hinglish:** Hum abhi bhi ise confirm kar rahe hain. Hamari team jaldi update degi.

### `rto_final`

- **English:** This order is already being returned to the seller, so it cannot be changed now. For help, contact {ops_contact}.
- **Hindi:** यह ऑर्डर विक्रेता को वापस जा रहा है, इसलिए अब इसे बदला नहीं जा सकता। मदद के लिए {ops_contact} से संपर्क करें।
- **Tamil:** இந்த ஆர்டர் ஏற்கனவே விற்பனையாளருக்குத் திருப்பி அனுப்பப்படுகிறது, எனவே இப்போது மாற்ற முடியாது. உதவிக்கு {ops_contact} ஐத் தொடர்பு கொள்ளுங்கள்.
- **Hinglish:** Yeh order seller ko wapas ja raha hai, isliye ab badla nahi ja sakta. Madad ke liye {ops_contact} se sampark kijiye.

### `write_failed`

- **English:** Sorry, we could not make this change. Our team will contact you.
- **Hindi:** माफ़ कीजिए, हम यह बदलाव नहीं कर पाए। हमारी टीम आपसे संपर्क करेगी।
- **Tamil:** மன்னிக்கவும், இந்த மாற்றத்தைச் செய்ய முடியவில்லை. எங்கள் குழு உங்களைத் தொடர்பு கொள்ளும்.
- **Hinglish:** Sorry, hum yeh badlaav nahi kar paaye. Hamari team aapse sampark karegi.

### `tms_busy`

- **English:** Sorry, our system is busy. Please send your message again in a minute.
- **Hindi:** माफ़ कीजिए, हमारा सिस्टम अभी व्यस्त है। कृपया एक मिनट बाद संदेश दोबारा भेजें।
- **Tamil:** மன்னிக்கவும், எங்கள் அமைப்பு இப்போது பிஸியாக உள்ளது. ஒரு நிமிடம் கழித்து மீண்டும் செய்தி அனுப்புங்கள்.
- **Hinglish:** Sorry, hamara system abhi busy hai. Please ek minute baad message dobara bhejiye.

### `opt_out_done`

- **English:** Okay. You will not get any more messages from us.
- **Hindi:** ठीक है। आपको हमसे और कोई संदेश नहीं आएगा।
- **Tamil:** சரி. இனி எங்களிடமிருந்து எந்தச் செய்தியும் வராது.
- **Hinglish:** Theek hai. Aapko humse aur koi message nahi aayega.

### `abuse_close`

- **English:** Sorry for the trouble. We will end this chat here. For help with your order, contact {ops_contact}.
- **Hindi:** परेशानी के लिए माफ़ी चाहते हैं। हम यह चैट यहीं बंद कर रहे हैं। ऑर्डर में मदद के लिए {ops_contact} से संपर्क करें।
- **Tamil:** சிரமத்திற்கு மன்னிக்கவும். இந்த உரையாடலை இங்கே முடிக்கிறோம். உங்கள் ஆர்டர் தொடர்பான உதவிக்கு {ops_contact} ஐத் தொடர்பு கொள்ளுங்கள்.
- **Hinglish:** Pareshani ke liye maafi chahte hain. Hum yeh chat yahin band kar rahe hain. Order mein madad ke liye {ops_contact} se sampark kijiye.

### `handover`

- **English:** Sure. Someone from our team will contact you.
- **Hindi:** ज़रूर। हमारी टीम से कोई आपसे संपर्क करेगा।
- **Tamil:** நிச்சயமாக. எங்கள் குழுவிலிருந்து ஒருவர் உங்களைத் தொடர்பு கொள்வார்.
- **Hinglish:** Zaroor. Hamari team se koi aapse sampark karega.

### `no_promise`

- **English:** Sorry, we cannot change the price of this order.
- **Hindi:** माफ़ कीजिए, हम इस ऑर्डर की कीमत नहीं बदल सकते।
- **Tamil:** மன்னிக்கவும், இந்த ஆர்டரின் விலையை மாற்ற முடியாது.
- **Hinglish:** Sorry, hum is order ki keemat nahi badal sakte.

### `off_topic`

- **English:** Sorry, we can only help with your {brand} delivery.
- **Hindi:** माफ़ कीजिए, हम सिर्फ़ आपकी {brand} डिलीवरी में मदद कर सकते हैं।
- **Tamil:** மன்னிக்கவும், உங்கள் {brand} டெலிவரி பற்றி மட்டுமே உதவ முடியும்.
- **Hinglish:** Sorry, hum sirf aapki {brand} delivery mein madad kar sakte hain.

### `unclear`

- **English:** Sorry, we did not understand that.
- **Hindi:** माफ़ कीजिए, हम समझ नहीं पाए।
- **Tamil:** மன்னிக்கவும், புரியவில்லை.
- **Hinglish:** Sorry, hum samajh nahi paaye.

### `reminder`

- **English:** A reminder about your {brand} order: please reply to our message above, so we can deliver it.
- **Hindi:** आपके {brand} ऑर्डर के बारे में याद दिला रहे हैं: ऊपर वाले संदेश का जवाब दीजिए, ताकि हम डिलीवरी कर सकें।
- **Tamil:** உங்கள் {brand} ஆர்டர் பற்றி ஒரு நினைவூட்டல்: நாங்கள் டெலிவரி செய்ய, மேலே உள்ள செய்திக்குப் பதில் அனுப்புங்கள்.
- **Hinglish:** Aapke {brand} order ke baare mein ek reminder: upar wale message ka jawab dijiye, taaki hum delivery kar sakein.

### `button_yes`

- **English:** Yes
- **Hindi:** हाँ
- **Tamil:** ஆம்
- **Hinglish:** Haan

### `button_no`

- **English:** No
- **Hindi:** नहीं
- **Tamil:** இல்லை
- **Hinglish:** Nahi

### `chat_placeholder`

- **English:** Type a message
- **Hindi:** संदेश लिखिए
- **Tamil:** செய்தியை எழுதுங்கள்
- **Hinglish:** Message likhiye

### `chat_send`

- **English:** Send
- **Hindi:** भेजिए
- **Tamil:** அனுப்பு
- **Hinglish:** Bhejiye

### `chat_not_sent`

- **English:** Not sent. Check your connection and try again.
- **Hindi:** संदेश नहीं गया। कनेक्शन देखकर फिर भेजिए।
- **Tamil:** அனுப்ப முடியவில்லை. இணைப்பைச் சரிபார்த்து மீண்டும் முயலுங்கள்.
- **Hinglish:** Message nahi gaya. Connection check karke dobara bhejiye.

### `chat_team`

- **English:** Dellivery team
- **Hindi:** Dellivery टीम
- **Tamil:** Dellivery குழு
- **Hinglish:** Dellivery team

### `call_confirm_ask`

- **English:** Is that right? Please say yes, or tell me what to change.
- **Hindi:** क्या यह सही है? हाँ बोलिए, या बताइए कि क्या बदलना है।
- **Tamil:** இது சரியா? ஆம் என்று சொல்லுங்கள், அல்லது எதை மாற்ற வேண்டும் என்று சொல்லுங்கள்.
- **Hinglish:** Kya yeh sahi hai? Haan boliye, ya bataiye kya badalna hai.

### `call_start`

- **English:** Talk to our AI agent
- **Hindi:** AI एजेंट से बात करें
- **Tamil:** AI உதவியாளருடன் பேசுங்கள்
- **Hinglish:** AI agent se baat kijiye

### `call_end`

- **English:** End call
- **Hindi:** कॉल बंद करें
- **Tamil:** அழைப்பை முடிக்கவும்
- **Hinglish:** Call band kijiye

### `call_note`

- **English:** You are talking to an AI agent, and Google processes the audio. Please do not say your address, phone number or OTP.
- **Hindi:** आप AI एजेंट से बात कर रहे हैं, और ऑडियो Google प्रोसेस करता है। कृपया अपना पता, फ़ोन नंबर या OTP न बोलें।
- **Tamil:** நீங்கள் AI உதவியாளருடன் பேசுகிறீர்கள், ஆடியோவை Google செயலாக்குகிறது. உங்கள் முகவரி, தொலைபேசி எண் அல்லது OTP-ஐ சொல்ல வேண்டாம்.
- **Hinglish:** Aap AI agent se baat kar rahe hain, aur audio Google process karta hai. Please apna address, phone number ya OTP mat boliye.

### `call_failed`

- **English:** The call did not connect. Allow the microphone and try again, or keep typing here.
- **Hindi:** कॉल कनेक्ट नहीं हुई। माइक्रोफ़ोन की अनुमति देकर फिर कोशिश करें, या यहीं लिखें।
- **Tamil:** அழைப்பு இணையவில்லை. மைக்ரோஃபோனை அனுமதித்து மீண்டும் முயலுங்கள், அல்லது இங்கேயே எழுதுங்கள்.
- **Hinglish:** Call connect nahi hui. Microphone allow karke dobara try kijiye, ya yahin type kijiye.

## The formal tone

A brand with the formal tone (brand_config) gets these instead of the ones above with the same name.

### `greet`, formal

- **English:** Dear customer,
- **Hindi:** आदरणीय ग्राहक,
- **Tamil:** மதிப்பிற்குரிய வாடிக்கையாளரே,
- **Hinglish:** Namaste ji,

### `greet_name`, formal

- **English:** Dear {name},
- **Hindi:** नमस्ते {name} जी,
- **Tamil:** வணக்கம் {name} அவர்களே,
- **Hinglish:** Namaste {name} ji,

### `done_ack`, formal

- **English:** Thank you. Your request is complete.
- **Hindi:** धन्यवाद। आपका अनुरोध पूरा हो गया है।
- **Tamil:** நன்றி. உங்கள் கோரிக்கை நிறைவடைந்தது.
- **Hinglish:** Dhanyavaad. Aapka kaam poora ho gaya hai.

### `handover`, formal

- **English:** Certainly. A member of our team will contact you.
- **Hindi:** जी ज़रूर। हमारी टीम के एक सदस्य आपसे संपर्क करेंगे।
- **Tamil:** நிச்சயமாக. எங்கள் குழுவைச் சேர்ந்த ஒருவர் உங்களைத் தொடர்பு கொள்வார்.
- **Hinglish:** Ji zaroor. Hamari team ke ek sadasya aapse sampark karenge.

## Words inside the templates

Days, months and slots, as the app fills them in.

### `today`

- **English:** today
- **Hindi:** आज
- **Tamil:** இன்று
- **Hinglish:** aaj

### `tomorrow`

- **English:** tomorrow
- **Hindi:** कल
- **Tamil:** நாளை
- **Hinglish:** kal

### `or`

- **English:** or
- **Hindi:** या
- **Tamil:** அல்லது
- **Hinglish:** ya

### `slots`

- **English:** morning, afternoon, evening
- **Hindi:** सुबह, दोपहर, शाम
- **Tamil:** காலை, மதியம், மாலை
- **Hinglish:** subah, dopahar, shaam

### `weekdays`

- **English:** Mon, Tue, Wed, Thu, Fri, Sat, Sun
- **Hindi:** सोमवार, मंगलवार, बुधवार, गुरुवार, शुक्रवार, शनिवार, रविवार
- **Tamil:** திங்கள், செவ்வாய், புதன், வியாழன், வெள்ளி, சனி, ஞாயிறு
- **Hinglish:** Mon, Tue, Wed, Thu, Fri, Sat, Sun

### `weekday_names`

- **English:** Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday
- **Hindi:** सोमवार, मंगलवार, बुधवार, गुरुवार, शुक्रवार, शनिवार, रविवार
- **Tamil:** திங்கள், செவ்வாய், புதன், வியாழன், வெள்ளி, சனி, ஞாயிறு
- **Hinglish:** Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday

### `months`

- **English:** Jan, Feb, Mar, Apr, May, Jun, Jul, Aug, Sep, Oct, Nov, Dec
- **Hindi:** जनवरी, फ़रवरी, मार्च, अप्रैल, मई, जून, जुलाई, अगस्त, सितंबर, अक्टूबर, नवंबर, दिसंबर
- **Tamil:** ஜனவரி, பிப்ரவரி, மார்ச், ஏப்ரல், மே, ஜூன், ஜூலை, ஆகஸ்ட், செப்டம்பர், அக்டோபர், நவம்பர், டிசம்பர்
- **Hinglish:** Jan, Feb, Mar, Apr, May, Jun, Jul, Aug, Sep, Oct, Nov, Dec
