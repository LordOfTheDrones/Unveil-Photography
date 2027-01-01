Unveil - clean, review, develop and colour infrared photos and videos
===================================================================
Made for a full-spectrum Nikon D90 (also handles other cameras' RAW, JPEG,
HEIC, HIF, TIFF and video files).

Setting up on a computer (Windows 10/11)
  1. Copy this whole Unveil folder anywhere you like (e.g. Documents\Unveil).
     In a downloaded zip: right-click it, choose Extract All, and use the new folder.
  2. Double-click Install_Unveil.bat. A window opens that shows what is on this computer
     already and lets you tick the rest. It:
       - finds Python 3.10+ or installs Python 3.13 (with winget), which it also offers
         when yours is too new for the optional AI models (such as 3.15),
       - installs the libraries Unveil needs (requirements.txt),
       - offers ffmpeg (videos with sound), Darktable and GIMP (all optional),
       - makes Start menu / desktop shortcuts called Unveil,
       - checks that everything loads.
     Without the window: Install_Unveil.bat /text asks the same as text, and
     Install_Unveil.bat /yes takes the usual answers without asking.
  3. Start Unveil from the shortcut, or double-click Start_Unveil.bat.
  Run Install_Unveil.bat again whenever you like (after moving the folder, to update
  the libraries, or to add the optional programs later).
  Newer versions: Settings > Updates in Unveil.

Setting up on Linux (Fedora, also Debian/Ubuntu)
  In a terminal in this folder:  bash install.sh   (see README-Linux.md)

New in 1.54
  Unveil tells you which masks may be wrong (Develop > Masks)
  - After finding masks, those Unveil isn't sure about get a warning sign in the list. Pick one to
    read why, such as "about 65% of this mask is doubtful and may be plants".
  - "Show doubtful places" puts orange stripes on the places it isn't sure about. Take what is wrong
    out with the brush, and its stripes go too. "This mask is right" takes the warning away.
  - Subject, Background and Object masks are checked too, and masks found again on other photos.
    "Develop selected" in the Library says how many photos have masks to check; the log has their names.
  - It is an estimate: some marked masks are right, and a mask without a sign can still be wrong.

New in 1.53
  Update Unveil from inside Unveil, and try other versions
  - Settings > Updates checks GitHub for a newer version and changes to it. You don't have to download or unpack a zip
    any more. Unveil downloads it, tries whether it starts on this computer, closes and starts again.
  - The list shows every kind of version: stable for everyday use, preview for what comes next (when there is one), each
    new feature on its own, and released versions. Choose one to read what's new in it and what it doesn't have.
  - Your settings, edits, albums and logs stay when you change. Before each change Unveil keeps a copy of your settings,
    albums and edits. "Put settings back" returns to one, and the last five are kept.
  - "Go back" returns to the version you had before, without internet. A hot-pixel map you have trained is never replaced.
  - A version that isn't the stable one says so in the window's title, on the start-up screen and in the log.
  - Versions from before this one have no Updates in their Settings. To come back from one, double-click
    Change_version.bat in Unveil's folder (on Linux: unveil-change-version). It also helps if Unveil doesn't start.
  - Once a day, when it starts, Unveil looks whether there is a newer version and says so at the bottom right. Nothing is
    downloaded until you say so, and you can turn it off. GitHub sees your internet address, but nothing about you,
    your computer or your photos is sent.

New in 1.52
  Clean is quicker, and keeps fine detail
  - Twelve RAW photos that took 44 seconds now take 25, and 20 instead of 31 when no hotspot has to be taken
    out (4 cores, Linux). Saving TIFFs, taking out a hotspot and finding hot pixels are what got quicker.
  - Run Install_Unveil.bat once more (install.sh on Linux) for the quicker saving: it adds a small library.
    Without it everything works, and TIFFs are saved as quickly as before. Cleaned TIFFs are about 3% bigger than in 1.51.
  - Noise reduction no longer takes twigs, grass and other fine detail for noise in photos with little noise,
    so cleaned photos look crisper. The noisier a photo is, the closer it stays to how it was done before.
  - Photos you cleaned before keep their look. Clean them again if you want the difference. Edits in Develop
    look the same as before.

New in 1.51.1
  Clean: Stop works at once, a log with pictures, and no sleep while it works
  - Stop ends the photos in progress straight away. Before, it could go on for as long as two whole
    rounds of photos, and those were saved without being counted. Now each photo is either finished,
    counted and remembered, or not touched at all and cleaned again next time. A photo that is just
    being saved is still finished, which takes a few seconds at most.
  - The Log page shows the photos themselves: which are being cleaned now, what is being done to them
    and how far they are, and below those what was done to each finished photo, or why it couldn't be
    cleaned. Click a finished photo to see its cleaned copy large; click it again to follow the work.
    Show the full log has every line as text, as before.
  - Options > Keep the computer awake while cleaning: the computer doesn't go to sleep by itself until
    the photos are done. It is on to begin with. On Windows the screen may still go dark; on Linux it
    stays on. While a folder is watched it only counts when a photo is being cleaned.
  - The diagnostics log ends with how many photos were done and whether it was stopped.

New in 1.51
  Take your edits from the phone to the PC, and back
  - Save edit file puts the edit of a photo in a small file that ends in .unveil, with its masks. On the PC the button is in
    Develop, under the panel, and in the Library for all selected photos. In the phone app it is in the menu with the
    three dots, and Save all edits is on the start screen. The app saves in Download/Unveil and offers to share the file.
  - Get the file to the other side by cable, mail or a cloud folder. Open edit file gives the photos their edits. You can
    also drop the file on Unveil's window, or tap it on the phone.
  - The photos themselves aren't in the file: each side needs its own copy. Unveil knows a photo by what is in it, so
    its name and folder don't matter.
  - Unveil asks before an edit you made on the PC is replaced, and you can undo it. In the app, Undo brings it back too.
  - The phone can't do everything the PC can, such as Darktable's RAW development, lens correction, flat fields and HDR.
    The app says what looks different. Those settings stay with the edit and are still there when it comes back.
  - An edit file from a newer Unveil works too: what this one doesn't know is kept and said.

New in 1.50
  HEIC and HIF photos open like any other photo
  - Photos from phones (HEIC) and the HIF files that Canon, Sony and other cameras save show in the Library, Review
    and Combine, and Develop can edit them. They are saved as JPEG, TIFF or PNG. Clean doesn't take them yet.
  - Canon's HIF files (HDR PQ) have 10 bits per colour and are made for an HDR screen; shown as they are, they look
    flat and grey. Unveil gives them ordinary brightness and colours, and fits the brightest parts in below
    white, so that clouds and lights keep their detail.
  - A RAW and its HIF show as one photo, as a RAW and its JPEG do.
  - This needs one more library, pillow-heif. Run Install_Unveil.bat again (on Linux: install.sh) to add it. Without
    it, Unveil works as before and says what is missing when you open such a photo.

New in 1.49
  Smart albums: albums that fill themselves
  - Choose filters in the Library as usual (Lens and filter, the search, Show, a date), then click "Save as smart album..."
    under the buttons, or "New smart..." beside Albums. It looks in every folder in the Library, or in one folder and the
    folders inside it.
  - Each time you open it, it shows the photos that fit now: tag or rate a photo and it joins or leaves by itself.
  - Its filters appear on the buttons. Change them to look further, or keep them with "Save changes". When you go back to a
    folder, the filters you had there come back.
  - Right-click a smart album to change its name or folder, to delete it, or to use its filters on the folder that is open.
  Stacks: a burst shows as one photo
  - Right panel, Stacks: "Stack bursts" stacks photos taken right after one another with the same camera. "Stack selected"
    (Ctrl+G) makes a stack of any photos, and "Stack these sets" under Similar photos uses the last search.
  - Click the number on a stack to open or close it (S; Shift+S for all). The top photo shows while it is closed: open the
    stack, select another and click "Put on top" to change it. Unstack (Ctrl+Shift+G) takes it apart, Undo takes that back.
  - What you do with a closed stack is done to its top photo only. Right-click > "Select all photos of the stack" for all.
  - View > "Stacks as one photo" switches them off. No photo is moved or changed.

New in 1.48
  Masks that separate the whole photo (Develop > Masks)
  - "Find all parts of the photo" makes a mask each for clear sky, clouds, plants, ground, walls,
    poles and wires, water and people, as far as they are in the photo. It takes some seconds.
    Each part also has a button of its own. "Show all masks in colours" shows what is covered.
  - Wires, poles and bare branches against the sky are traced in the photo, so the sky mask now
    leaves them out. Sky masks you made before stay as they are.
  - Copy such an edit to other photos and the parts are found again on each one.
  Every mask can have its own look
  - "Look inside the mask" gives a mask any look of the Look tool, or one of your own. Point at a
    look to try it. Where two masks meet, one look fades gently into the other.
  - Presets sets the sliders for what the mask is of: deep blue sky, stormy clouds, golden leaves,
    warm stone and more. "Save as preset..." keeps your own, with the mask's look.
  - Colour strength and Colour give a mask a colour while its light and dark stay. They also work on
    grey infrared, such as from an R72 filter, where Saturation has nothing to strengthen.
  - Soft edge sets how wide the fade is, Grow or shrink moves the edge.

New in 1.46
  Clean takes the hotspot out of dark parts too
  - A hotspot is stray light on top of the picture, so it shows most on dark things in the middle, such as a
    tree trunk or a dark cloud. Clean now takes that light away instead of darkening everything by the
    same percentage, which left dark parts a little blue. Your flat fields stay as they are.
  - Photos you cleaned before keep their look. Clean them again if you want the difference.

New in 1.45.1
  - Import from card opens its window again. In 1.44 and 1.45 the button did nothing.

New in 1.45
  Look at photos large in the Library, and choose the best of a series
  - Three buttons at the bottom left: thumbnails (G), one large photo (E), and culling (X), which shows 2 to 6 photos side
    by side in place of the thumbnails.
  - Left and Right go through the photos. In culling the gold frame moves first, and then the photos move along one by one,
    so each can be compared with the ones beside it. The next photos are loaded while you look.
  - Select several photos first to go through only those.
  - Stars, Reject, labels, tags and keywords work on the photo with the gold frame. With View > Next photo after a rating
    you can go through a whole folder with only the number keys.
  - Z switches between the whole photo and 100%, and + and - zoom. Photos side by side zoom together, and the next
    photo opens at the same place, to compare sharpness.
  - Esc goes back to the thumbnails, Enter opens the photo in Develop.
  - Compare shows photos that are made smaller without a grainy look.

New in 1.44
  A Library that works like Darktable's and Lightcraft's
  - Photos as large as you like: the slider at the bottom right, + and -, or Ctrl+mouse wheel. They fill the width, and
    larger ones are loaded sharp.
  - Each photo shows its name, filter tag, stars, colour label and what has been done with it. Point at a photo and click its
    stars to rate it, or all the selected photos if it is one of them. Click the same star again for none.
  - A bar under the photos: stars, Reject and colour labels for the selected photos, the order, and View.
  - Sorted by date, filter, lens and so on, the photos are under headings. Click a heading to select its photos.
    View sets headings by day, month or year, or turns them off.
  - New orders: colour label, camera, aperture, focal length and ISO. View > Then sort by adds a second order,
    for example by date and within a day by stars.
  - View > Next photo after a rating: a star, Reject or label key goes on to the next photo.
  - Dates, under the albums: click a year, month or day to see only its photos, and again for all.
  - Lens and filter > More buttons: the same for camera, stars, colour label, aperture, focal length and ISO.
    Show all for now (Ctrl+Shift+L) shows everything without losing what you chose.
  - F7 hides the folders and F8 the panel on the right. Enter opens the photo in Develop.

New in 1.43
  A better and faster filmstrip in Develop
  - It shows the photos as the Library does: in the same order, with the same lenses, filters and search, and also an
    album. The line above it says what it shows. A photo from elsewhere still shows the photos of its folder.
  - The next RAW photo is decoded while you look at this one, so going on to it takes a fraction of a second
    instead of a few seconds.
  - Stars and the filter tag are on the thumbnails, and rejected photos are faint.
  - Drag the line above it to make the photos larger or smaller. F6, or the arrow at the right, hides it.
  - Folders with thousands of photos no longer slow it down.

New in 1.42
  Find photos by lens and filter in the Library
  - Lens and filter (Ctrl+Shift+F) opens a strip with a button for every filter tag and every lens of the open
    folder or album, and how many photos each has. Click one or more to show only those, or choose Hide to
    leave them out. Filters and lenses work together: 720nm with the 35mm lens, or everything but 590nm.
    They also work with Show and the search. This replaces the filters that were listed under Show.
  - Photos without a filter tag or a lens have buttons too, to find what still needs one.
  - Sort: by name, date taken, filter, lens or rating; the arrow turns the order round. By filter, the photos of
    a filter are also in order of their lens, and the other way round. An album can keep its own order.
    Unveil remembers the choice. Compare, Slideshow, Print and Rename follow the order.
  - The search also finds lenses, such as soligor or "35mm".

New in 1.41
  Hotspots without a flat field that fits exactly
  - Clean tries the nearest flat field for the same camera, lens and filter: up to 2 stops and about a third
    of the zoom position away. It measures how much of that hotspot is in the photo, takes no more off
    than the flat field has, and leaves the photo alone when the hotspot doesn't show clearly.
  - Learn a lens and Train the maps count zoom positions close to each other together (such as 24 to 28 mm), so
    zoom lenses need far fewer photos.
  - Learn a lens flags photos set to a zoom lens that have no zoom position recorded, because they may be from
    another lens. You can set their lens there, or take them off the list. (1.41.1)
  - The log says for which camera, lens, filter, zoom positions and apertures a flat field is missing.
  - Cameras that only write a lens's numbers, such as the Nikon D90: a lens you added with the same numbers
    now counts as the same lens, whether you set it for a photo or not.
  - What Unveil learned about a lens under the name the camera writes (such as EF35mm f/1.4L USM) stays in use
    after you set that lens to one of your own with the same numbers. Before, those photos were cleaned
    without taking off the hotspot. (1.41.2)
  - The diagnostics log also has Unveil's version and, for each RAW photo, its lens, filter, the hotspot and
    light leak fixes that were made, and why a hotspot was left. (1.41.3)

New in 1.40
  Your own lenses, for those a camera doesn't recognise
  - After an import, the Library asks which lens was used for photos that don't say it. Select the photos of
    each lens and choose it. "Not now" leaves them as they are.
  - Set lens (Library, also in the right-click menu) does the same for photos you have already. With nothing
    selected it finds those in the folder that don't say their lens.
  - My lenses (Library, Develop > Crop > Lens correction, and Settings > Data) keeps your lenses and their numbers. A name such
    as "Soligor 35mm f/2.8" fills in the numbers by itself.
  - Search online for a profile looks in the database of the Lensfun project. It is downloaded once (1.5 MB) and
    searched on your computer, so the name of your lens isn't sent anywhere. Many old lenses aren't in it.
    The profile you choose fills in the widest aperture, unless you typed one. (1.40.1)
  - Every lens has its own flat fields and light leak maps. Learn from its photos puts all photos of a
    lens in Clean > Learn a lens, and Clean and Develop then choose what belongs to that lens.
  - Manual lenses don't tell the camera the aperture. Choose it with the lens if you remember it. Otherwise
    Unveil learns the lens without it, and uses that for photos without one.
  - Stars and keywords that another program saved twice within a moment are always read again. (1.40.2)

New in 1.39
  Cleaning fixes hot pixels, the lens's hotspot and light leaks in one go
  - Clean looks at each RAW photo's camera, lens, zoom position, filter tag, aperture and exposure and
    does only what that photo needs. The log says what was done to it, and why photos were left alone.
  - The hotspot is taken off when a flat field fits the photo and shows a hotspot at its aperture. The
    lens's dark corners stay, for Develop. There, Flat field > Automatic knows that the hotspot is gone
    already, as long as the cleaned copy stays in its output folder. A DNG keeps its hotspot. After
    cleaning a photo again that you corrected by hand, take back the correction in Develop.
  - Clean > Light leaks makes leak maps from the lens-cap photos you checked: one for the camera if the
    leak is in the body, or else one for each lens and zoom position. Cleaning measures how much of the
    leak is in a photo and takes that out of the RAW data, so out of DNGs too. If that can't be told
    for certain, the photo stays as it is. A leak past the lens cap isn't there without the cap.
  - After cleaning, Unveil says which of the photos can train the hot-pixel map, the lens's flat fields or
    the leak maps, and remembers them until there are enough. Train the maps does it; without that
    click nothing changes. New flat fields build on what was learned before, and the old ones stay.
  - All three can be switched off in Clean > Options. Sets that were in the queue already are cleaned as
    they were set up.
  - The light leak check leaves out photos shorter than half a second and other ordinary photos.
  1.39.1: Unveil no longer crashes when you stop the download of an AI model, or close a window (Rename,
  People, Print, hotspots, Compare, slideshow) while it is still reading photos.
  1.39.2: after making flat fields, Unveil says that cleaning uses them too, and where to find Automatic.

New in 1.38
  Light leaks: does infrared light get into the camera?
  - Clean > Light leaks measures RAW photos taken with the lens cap on: how strong a leak is, what it
    looks like, whether it is probably infrared, and after how many seconds it starts to show.
  - With photos at two or more zoom positions or with different lenses it also tells whether the
    light comes in past the lens cap or into the camera itself.
  - Send to... in the Library has it too, and Save report... includes it.
  - Learn a lens no longer calls dark corners a hotspot when all photos were taken wide open.

New in 1.37
  Send photos from the Library to the lists that measure them
  - Send to... in the Library (also in the right-click menu) adds the selected photos to Check for a
    hotspot, Learn a lens or Hot-pixel map training. Send more from other folders as often as you
    like; the list keeps them all, and the photos' filter tags are used.
  - Settings > Hot-pixel map training has a list of chosen photos: learn from only those, or use them
    as dark frames (taken with the lens or body cap on). It still reads whole folders too.

New in 1.36
  Hotspots: much faster, more accurate, and better versions of the flat fields you have
  - Check for a hotspot, Learn from my photos and Make flat fields prepare RAW photos about ten times
    faster, and several at a time.
  - Learn from my photos uses 4 or more apertures to correct each other's colours, because a hotspot
    changes gradually from one to the next.
  - "Improve existing", next to Make flat fields, makes better versions of all flat fields you already
    have, without their photos: light from one side and dips in the middle go, and the colours of 4 or
    more apertures are corrected with each other. The old ones stay, for the edits that use them.

New in 1.35
  Hotspot tools in the Clean tab, with photos from several folders
  - The Clean tab has two new pages next to Log and Queue: "Check for a hotspot" and "Learn a
    lens". They do the same as the windows in Develop and the Library.
  - Both have a list of photos, like Clean's own: add photos or whole folders as often as you like,
    drop them on it, remove some, then click Check or Learn. Photos from different folders are
    measured together, and those measured before go quickly when you add more.
  - Photos that were left out say why in the list, and measuring can be stopped.

New in 1.34
  Learn a lens from ordinary photos
  - Learn from my photos (Develop > Retouch > Infrared hotspot, or right-click photos in the
    Library > "Learn the lens from these photos"): choose 20 or more different photos taken with
    one lens and filter, at least 8 at about the same aperture. Unveil works out the hotspot and
    dark corners they have in common, and makes flat fields from them. No test shots are needed.
  - Find hotspot uses the flat field for your lens, filter and aperture when there is one and the
    photo shows that hotspot, instead of guessing its shape.
  - A lamp or window that lights the target from one side no longer ends up in new flat fields.
    Those you made before stay as they are: if the light came from one side, make them again
    from the same photos. The new ones get "(2)" in their name, and Automatic uses those.
  - 1.34.1: Learn from my photos is more exact in the very middle, where a flat field could be a few
    percent too dark, and in the corners. It no longer takes dark corners at wide apertures for a hotspot.

New in 1.33
  Infrared hotspots: check a lens, and flat fields that choose themselves
  - Check for a hotspot (Develop > Retouch > Infrared hotspot, or right-click photos in the
    Library): give it photos of a plain wall or an overcast sky at several apertures. It says how
    strong the lens's hotspot is with your filter, and from which aperture it starts.
  - "Make flat fields" there makes one for every aperture in one go.
  - Flat field > Automatic uses the flat field that fits each photo's camera, lens, filter tag,
    focal length and aperture. Between two apertures it mixes the two. When none fits, it says so
    and leaves the photo as it is.
  - Flat fields now remember their filter. Automatic doesn't choose those you made before for a
    photo with a filter tag: make them again, or choose them by hand as before. Saved edits look
    the same.
  - 1.33.1: "Save report..." next to Check for a hotspot, and in its window, saves a text file with
    what was measured on each photo and which correction each saved photo got, before and after.
    It has photo names and camera settings, but no pictures and no folder names. Walls with a few
    marks are measured too, with a warning.
  1.33.2: no reports to Microsoft, in the PC program and in Unveil for Android
  - ONNX Runtime, the library by Microsoft that runs the optional AI models, tells Microsoft how it
    is used unless it is told not to. Unveil now switches that off. Your photos were never part of
    it. Nothing else in Unveil reports anything.

New in 1.32
  The sky mask works at night, in the PC program and in Unveil for Android
  - A second model, trained for Unveil on photos turned into nights, finds starry skies and the
    Milky Way, where the first often found nothing. Both come with Unveil (12 MB each).
  - Masks you made before stay as they are. To find the sky again, make a new sky mask.

New in 1.31
  Unveil for Android: smart masks
  - Masks > New mask finds the sky, the subject, the background, or an object you draw a box around
    or tap. Tap again to add a part of it or to leave one out, or use the brush.
  - The sky works at once. The first time you use the others, the app asks to download a small AI
    model (44 MB for subject and background, 127 MB for objects). It runs on the phone, your photos
    are never sent anywhere, and nothing else in the app needs it. About removes the models again.
  - Nothing changes in the PC program.

New in 1.30
  Unveil for Android: more of Develop, masks and retouching
  - Retouch: tap spots to heal, clone, take away dust shadows or red eyes, paint over an area to
    fill it, and find blemishes on faces.
  - Masks: change only part of a photo, by brush, gradient, ellipse, or a range of brightness or
    colour. One finger paints or drags, two fingers zoom.
  - Crop: drag the corners or edges, choose a shape, straighten and tilt, by hand or automatically.
  - Curves for all colours, red, green and blue, and colour grading for shadows, midtones and
    highlights.
  - Glow, halation, grain, vignette, clarity, texture, dehaze, sharpening, noise and coloured edges.
  - A small message whenever the app is opening, saving or updating a photo. 1.30.1: with a bar
    that shows how far opening, cleaning and saving are.
  - Nothing changes in the PC program.

New in 1.29
  A page for changing Unveil's wording
  - Double-click tools\Edit_wording.bat (Linux: python3 tools/wording/edit_wording.py). A page
    opens in your browser with nearly every text in Unveil and its setup, a box to change each
    one, and a picture of the window it is in, drawn again with your wording.
  - Click something in the picture to change it. The page says when a text doesn't fit, and
    keeps the parts that Unveil fills in, such as a number or a file name.
  - Your changes are kept in a list until you save it or put it into this Unveil. They can be
    taken out again.
  - It runs on this computer only, and needs Python 3.12 or newer.

New in 1.28
  Unveil for Android, a first version
  - Open a RAW photo or a JPEG on the phone, clean it, choose a look or swap channels, change
    white balance, light and colour, and save a JPEG. It uses the same engine as the PC, so
    the same settings give the same photo.
  - It needs a 64-bit phone with Android 10 or newer. See android/README.md.
  - Nothing changes in the PC program.

New in 1.27
  Less memory, and quicker
  - Cleaning and opening RAW photos needs less than half the memory, and saving from Develop
    about a third less. Computers with little memory can clean more photos at once.
  - Cleaning and saving take less time. How much depends on the computer.
  - Your photos and saved edits come out the same as before.

New in 1.26
  Your open work after a crash
  - If Unveil or the computer crashed, or the power went, Unveil asks at the next start whether
    to restore what was open: the photo in Develop, the files picked in Clean, the photos
    selected and the search in the Library, where you were in Review, and your lists and
    choices in Combine. Tick the tabs you want back.
  - Edits in Develop were already saved a moment after each change. Now the very last change
    comes back too, even if you choose not to restore the tabs.
  - Work that was still running, such as cleaning or printing, is named but doesn't start again
    by itself. For cleaning it also says how far it had got.
  - Settings, edits, tags and the like are written so that a power cut can't leave an empty file.

New in 1.25
  A tidier folder
  - The scripts are in engine\ and the .bat files for tracking down problems in tools\, so
    that the folder shows mainly Install_Unveil.bat and Start_Unveil.bat.
  - Shortcuts, the GIMP plugin, your settings and your edits stay as they are. If you unpack
    this version over an older one, the old files aren't used, and setup offers to remove them.
  - On the command line, ir_hotpixel_fix.py is now engine\ir_hotpixel_fix.py.

New in 1.24
  Setup on Windows has a window of its own
  - Install.bat is now called Install_Unveil.bat, and opens a window instead of a command
    prompt: tick what you want, see how far it is, and start Unveil from it at the end.
  - If something fails it says what to do about it, and Try again goes on from there. Show
    details has everything it did; that is also kept in setup\last_setup.txt.

New in 1.23
  Skins
  - "Skin" at the top right of the window changes the colours of Unveil: Unveil (as before),
    Black, Charcoal, Grey, Middle grey, Light grey and White. It changes at once, and is
    remembered.
  - All but the first are neutral greys, so the window doesn't change how a photo's colours look.
    Middle grey is the best for judging brightness: on a dark window a photo looks brighter than
    it is, and prints come out too dark.
  - "Behind the photo" in the same list changes only what is around the photo, from black to
    white, whatever the skin.
  - Curves and the histogram stay on dark in every skin, and so do full screen and the slideshow.
    Your photos, edits and exports don't change.

New in 1.22
  Keywords and stars from the camera and other programs
  - Keywords saved inside Canon CR3 files show in the Library and are found by its search.
  - Stars show too: those you give on a Canon camera, and those other programs saved inside a
    photo or in a DSC_0001.xmp file. Unveil only reads them there.
  - Stars you give or take away in Unveil count before those. They are saved in Unveil's own
    .xmp file, and the photo and the other program's file stay as they are.
  - A photo that already has Unveil's .xmp file without stars, such as one with keywords, now
    shows its stars from the camera or other program.
  - A photo's stars come from its RAW, or from the JPEG shot with it if the RAW has none.

New in 1.21
  The AI features are optional
  - Setup, the start-up screen, each download and Settings now say so: you don't have to
    install or use any AI, and the rest of Unveil works without it.
  - Smart masks and AI noise reduction need Python 3.11 to 3.14. On another Python, Unveil asks
    when it starts: restart in Python 3.13, set it up if it isn't there yet, or go on with those
    features switched off. It can remember the answer; Settings > AI models opens the screen again.
  Self-test
  - Runs by itself, out of sight, the first time you open a new version. It has the lowest
    priority, takes a few minutes and stops when you close Unveil. A check that failed because
    the computer was busy is tried once more on its own.
  - A small pop-up shows how far it is. Hide moves that next to the Settings tab, Close puts it
    away. When it's done the pop-up says so, or a note next to the Settings tab if you hid or
    closed it, and there is a desktop notification.
  - Settings > Self-test > Test with my photos: choose a folder with about 10 photos (Settings
    lists which kinds) and Unveil tries RAW noise reduction, masks, faces, copying edits, HDR,
    renaming, places, printing to a PDF, Darktable and GIMP on copies of them. The masks and
    photos it makes are kept under Pictures there, for you to look at. Nothing leaves your
    computer.
  - The self-test no longer changes the GIMP plugin of the Unveil you use.
  GIMP on Windows
  - Unveil reads GIMP's version from its program file. It could fail to find it before, and then
    said "GIMP not found" and couldn't install its plugin.

New in 1.20
  Smart masks (Develop > Masks)
  - Sky, Subject, Background: one click makes an adjustment on that part of the photo. The mask
    shows in red until you move a slider.
  - Object: drag a box around one thing, or click it. Click again to add a part, right-click to
    leave one out, Esc when done. "Edit shapes" goes on with it later.
  - Brush strokes in the same adjustment add to the mask or erase from it, and "Add shape" puts
    several masks together.
  - Copy an edit to other photos and the sky, subject or background is found again on each one,
    also in the Library and when exporting. A picked object stays at the same place.
  - The first time, Unveil asks to download the models (about 190 MB). They run on your own
    computer: your photos aren't sent anywhere. Settings > AI models removes them again.
    Finished masks stay without them. Everything else works without the download.
  - They work on photos, not on videos.
  Develop
  - Noise reduction of RAW files has a choice (Adjust > Detail > RAW noise):
    Standard, as before; High quality, which keeps more texture and takes a few seconds
    longer; and AI (NIND), the cleanest at high ISO. Every photo has its own choice, and
    photos edited before keep Standard, so they look the same.
  - AI (NIND) is optional. Unveil asks before it downloads the model (55 MB, and once 17 MB for
    ONNX Runtime, which runs it). It runs on this computer: no photo is sent anywhere.
    Settings > AI models lists it, and removes it again.
  - The AI takes about two minutes for a 24 megapixel photo on a 4-core processor. You see High
    quality meanwhile and can go on editing. The result is kept, so opening, saving and
    printing the photo later is quick. Another RAW white balance means it runs again.
  - Develop selected and printing use the choice of each photo too. For many photos with
    the AI, count on minutes for each one.
  - It is for RAW files developed by Unveil, not by Darktable. JPEG and TIFF photos have
    the noise sliders, as before.
  - Find blemishes on faces (Retouch): looks for faces and heals the small dark spots on their
    skin, away from the eyes, nose and mouth. Each one is an ordinary spot: right-click its
    circle to keep it, drag it, or press "Undo last spot" to take all of them back. It works on
    infrared photos in any look, and needs no download.
  - It can miss faint spots and mark a freckle or a beard hair, so look at the circles. Faces
    that are small in the photo are left alone.
  Library
  - People (P, or "People..." at the top): finds the faces in the open photos and puts the ones
    that look like the same person together. Give them a name, and the search finds that
    person's photos. "Make an album" collects them from every folder.
  - It is off until you turn it on, which downloads 39 MB once. No photo is sent anywhere. The
    names and small pictures of the faces are kept in Unveil's data folder, not in your photos
    or exported files, and "Turn off..." can delete them.
  - Unveil only suggests, and names always come from you. "Not a person" is for dogs and
    statues, "Not Anna" for the wrong person, and Undo takes back each change. Small, blurred
    or turned faces are often left apart or not found.
  Settings
  - AI models lists the optional downloads, to get or remove them.
    "Download all..." gets every one that is missing in one go and puts it in the right place.
    Finding people stays off until you turn it on in the Library.
  - Outside programs: Darktable and GIMP are also found when they are installed for one user only
    (as winget does) or in a folder of your own.

New in 1.19
  Library
  - Albums (Library, under the folders): collect photos from any folder under a name of your
    own. Select photos and click "Add to album..." (Ctrl+B), use the right-click menu, or drag
    them onto an album. The photos stay in their folders, and one can be in many albums.
  - In an open album, search, ratings, Develop selected and the rest work as in a folder.
    "Remove from album" (Delete) takes photos out of the album only; nothing is deleted.
  - Photos that can't be found, on a drive that isn't connected for example, stay in the
    album and come back by themselves. Right-click the album to remove them for good.
  - Rename (Library, Ctrl+Shift+R): give the selected photos new names, put together from your own
    text, a number, the date and time taken, the camera, the filter and the old name. You see
    every new name first, and Undo rename gives the old ones back until Unveil is closed.
  - A RAW and its JPEG keep the same name, and edits, versions, ratings, keywords, filter tags
    and blur check results stay with the photo. A name that is in use is never overwritten: the
    photo gets _2 behind its name. Cleaned and exported copies keep the names they have.
  - The .xmp file next to a photo is renamed with it, so Darktable finds its edits there, but
    photos already in Darktable's own library must be imported there again.
  - Keywords from other programs show in the Library and are found by its search: those
    saved inside a JPEG, PNG, TIFF, DNG or RAW file (CR3 since 1.22), and those in a
    DSC_0001.xmp file from Lightroom, Bridge and others. Unveil only reads them there. If
    you remove one, that is noted in Unveil's own .xmp file, and the photo and the other
    program's file stay as they are.
  - Saved photos carry their keywords (Export and Develop selected, under Metadata), so
    other programs and websites can find them. Untick Keywords to leave them out. If you
    had chosen to save less than everything, they stay out until you tick it.
  - Map (Library, M): shows the photos in the open folder or album where they were taken, as
    small pictures. Click one to select its photos, double-click to open it or go closer.
  - Photos without a place (most cameras don't save one): select them, click "Place
    selected..." and click the map. Undo takes it back. The place is saved in the .xmp file
    next to each photo, where Darktable finds it too; the photo itself isn't changed, and
    exported files don't get a place given by hand.
  - The built-in map works without internet and shows coasts, borders and towns. Tick
    "Detailed map (internet)" for streets from OpenStreetMap. Unveil asks first: the map's
    server sees your internet address and which part of the map you look at, but not your
    photos.
  - Print (Ctrl+P): print the photos selected in the Library, or the one open in Develop,
    with their edits. A preview shows every page before it is printed.
  - 1 to 30 photos on a page, as large as fits or at a set size such as 10 x 15 cm, whole or
    filling the space, with margins, several copies of each photo and file names underneath.
  - Printed photos are sharpened for glossy or matte paper. The colours are matched by the printer, or
    with a colour profile (.icc) for your paper.
  - Choose "PDF file" as the printer to save the pages as a PDF.
  - Printing goes on in the background; Stop printing is at the bottom of the window.
  - Slideshow (Library, Ctrl+L): the selected photos one after the other on the whole screen,
    with your edits. With one photo or none selected it shows every photo in the list from
    there on, except rejected ones. Move the mouse for the controls: the time for each
    photo, fade, shuffle, repeat and names. Space pauses, Left / Right go back and
    on, Esc closes. The screen stays on while it plays.
  Develop
  - Paint area (Adjust > Foliage and skin): choose where picked skin is protected, so clothes,
    doors and walls of nearly the same colour keep the look. Paint over the skin to protect
    only that, or right-drag over what should be left out. "Show what is protected" marks it
    in red. Paste part has its own box for it.
  - Red eyes (Develop, Retouch): press "Fix red eyes" and click each pupil. Unveil finds its
    edge, darkens it and keeps the small reflection of the light. It also works on pupils
    that glow white, as they can in infrared, and on animals' eyes. The circle can be
    dragged, resized and taken back like a removed spot.
  - HDR (Develop > Adjust > HDR): on phones and screens that can, bright leaves, clouds and
    snow shine brighter than white, using the light above white that RAW files hold. Set how
    bright they may get and how much, and tick "Show what gets brighter" to see where, on
    any screen.
  - Save HDR photos as JPEG, in Export or Develop selected: the file looks the same as before on
    ordinary screens and programs, and brighter where HDR is supported. TIFF and PNG are
    saved without HDR.
  - View in HDR shows the photo on the whole screen; Space compares it with and without. On
    Windows, first switch HDR on in Settings > System > Display. If the screen has no HDR,
    Unveil says so and shows the ordinary photo.
  - HDR is off unless you tick it, and your edits look the same as before.
  Settings
  - MIDI controllers (Settings > MIDI controller): move Develop's sliders with real knobs and
    faders, and give buttons any keyboard shortcut. Click Assign, then turn the knob or press the
    button. A button given to a slider resets it. The Behringer X-Touch Mini has a ready-made
    layout; its knob lights follow the sliders.
    After opening another photo a knob waits until it reaches its slider, so the photo doesn't
    jump. A whole turn is one step to undo. Nothing extra needs installing.
    If only every second press of a button works, set the button to "momentary" in the
    controller's own program.

New in 1.18.1
  A clean-up version: no new tools, but many problems fixed.
  - Broken files: an empty, cut-off or wrongly named photo or video is refused with the
    reason, in every tab, and the rest are still done. A JPEG that stops halfway still
    opens in Develop, which says that part of it is missing.
  - A damaged settings, tag or edit file no longer stops Unveil or a photo from opening.
    The damaged file is kept beside the new one with .bad at the end of its name.
  - A damaged hot-pixel map no longer stops RAW photos from opening in Develop.
  - Photos with the same name from two cards or folders no longer replace or skip each
    other when importing, cleaning or using Develop selected.
  - Folders with accents or other alphabets in their name work in every tab on Windows.
  - Develop: a photo opened for the first time no longer takes over the last photo's spots,
    crop and masks. Automatic straightening no longer holds up the window.
  - Clean: problems are counted and named instead of ending with "Finished".

New in 1.18
  - Keywords (Library, Ctrl+K): type keywords for one or many selected photos. Click a
    keyword to remove it, give it to the whole selection, or find the photos that have it.
    They are saved in the .xmp file next to each photo, with its rating; the photo itself
    isn't changed.
  - Search (Library, Ctrl+F): finds photos in the open folder by file name, keyword, filter
    or subfolder. Tick "Include subfolders" to search those too.

New in 1.17
  - Keyboard shortcuts (Settings > Keyboard shortcuts): see every shortcut, give it your own
    keys, more than one, or none. Unveil warns you when keys are already in use, and you can
    go back to the original keys for one shortcut or all of them.

New in 1.16
  - Export and Develop selected: choose the colour space (sRGB, Display P3, Adobe RGB,
    ProPhoto RGB; the profile is put in the file) and sharpen for a screen or for glossy or
    matte paper.
  - Watermark: your name or a picture such as a logo, with its place, size and opacity and
    a preview. Your originals and edits stay without it.
  - Metadata: save everything, only camera details (not the place), only author and
    copyright, or nothing, and fill in your own author and copyright.
  - Unless you change these, photos are saved exactly as before.

New in 1.15
  - History (Develop, H): keep several versions of a photo's edit under their own names, and go
    back to any step. Steps and versions, and so Undo, are still there after closing Unveil.

New in 1.14
  - Copy edit and Paste edit (Library): give any number of photos another photo's edit without
    exporting them, and tick which parts they get (look, white balance, crop, masks ...).
    Undo paste gives them their own edits back. In Develop: Paste part, and To more photos.

New in 1.13.1
  - Pick skin takes several places (Add skin), as a face and a hand are often in different
    light, and reaches less far around each, so clothes and walls keep more of the look.
  - Fixed: a thumbnail could now and then stay on the camera's picture instead of the
    infrared one.

New in 1.13
  - Foliage and skin (Adjust): change the hue, saturation and lightness of only the plants,
    whatever look is on, and click someone's skin so a look such as Aerochrome doesn't turn
    it the colour of the plants.
  - Black and white from the sensor (Adjust > Channel swap / mixer): reads every pixel of a
    RAW file as brightness, for finer detail. Best with 720 nm and deeper filters.
  - Fill an area (Retouch): paint over a person, sign or wire and it is filled from what is
    around it. No AI: it only uses pixels of the same photo.

New in 1.12
  - Curves (Adjust): one for all channels, and one each for red, green and blue. Click to
    add a point, drag it, double-click it to remove it.
  - Colour grading (Adjust): wheels for shadows, midtones, highlights and everything.
  - Single colours (Adjust): click a colour on the photo and change only that colour's hue,
    saturation and lightness. Up to 8 per photo.
  - Vignette, halation and film grain sliders (Adjust > Effects), and Defringe for coloured
    edges of any colour (Adjust > Detail).
  - Look strength (Look): fades a look's colours and tone, or makes them stronger.

New in 1.11
  - Infrared hotspots without test shots: Develop > Retouch > Infrared hotspot > "Find
    hotspot" measures the coloured glow in the middle of the photo and removes it. It
    needs smooth areas (sky, snow, a wall); on other photos set Size, Brightness, Colour
    and Green by hand. A flat field from test shots still works, also together with it.

New in 1.10
  - Infrared thumbnails: the Library, Review and Develop's filmstrip show photos the way
    you edited them. RAW photos with a filter tag but no edit show a quick look for that
    filter (a red/blue swap for 550 to 720nm, black and white for 850nm). The camera's
    picture shows until the new one is ready; each is made once and kept.
    Library > "Infrared thumbnails" switches it off.
  - Compare (Library, or C): two to six selected photos side by side. Zoom and drag move
    all of them; untick "Link zoom" to line one up, then tick it again. Rate with 0-5 and
    R, take a photo out with Delete.
  - Full screen (F11 in the Library and Develop): Left / Right for the other photos,
    Z = 100%, F = fit, Esc closes.

New in 1.9
  - Your own white balance for each camera and filter: open a RAW photo of a grey or
    white card (or sunlit foliage) taken with the filter, choose the filter in the Look
    panel, then Adjust > "Save for this filter" and click the card. Photos from that
    camera with that filter tag start with it from then on, also when they are cleaned.
    The built-in 590nm and R72 values were measured on a D90; other cameras differ.
    Measuring again doesn't change photos you have already edited.
  - Develop says on the photo when its RAW white balance has changed.
  - Temperature and Tint follow the colours you see after a channel swap: warmer is
    warmer, where a red/blue swap used to turn it round. The slider's number changes
    when you swap; the photo doesn't, and saved edits look the same.
  - Clean and Combine keep the gradients in very strong colours, as Develop does (Clean >
    Output has a switch). Photos already cleaned stay as they are; clean them again to
    change them. Off for NDVI filter tags. Night-sky stacking works as before.

New in 1.8
  - New Develop layout: a strip of tools at the right edge (Look, Adjust, Crop,
    Retouch, Masks, Export), each with its own short panel.
  - Looks are shown as small pictures of your own photo. Hold the mouse on one to
    try it on the photo; click to use it. There is a search box.
  - Before / after (Y): drag the divider across the photo. Double-click centres it.
  - Undo and redo for the whole edit (Ctrl+Z, Ctrl+Shift+Z), per open photo.
  - Filmstrip: the other photos in the folder below the photo; Left / Right steps.
  - Export can save a smaller copy (choose the long edge).
  - Each group of settings shows when it was changed and has its own Reset.
    Click a slider's number to type a value; double-click a slider to reset it.
  - Keys in Develop: L E C S M tools, Ctrl+E export, J clipping, F fit, 1 = 100%,
    W pick neutral, Ctrl+Shift+C / V copy and paste settings.
  - Library, Clean, Review, Combine and Settings have the same look. In the Library
    the star buttons and Tag selected are no longer cut off.

New in 1.7.5
  - Strong infrared colours keep their gradients: colours too saturated for a normal
    photo used to be cut off while a RAW file was developed, which could turn a sky into
    one flat colour. They are now squeezed in smoothly, also in channel mixes that
    subtract a channel. Develop > White balance and exposure > "Keep gradients in very
    strong colours". On for photos you open from now on; edits you already saved keep
    looking the same until you tick it, and it stays off for NDVI.
  - Temperature and Tint go to 200: beyond 100 they get stronger quickly (3 stops at
    200, was 0.6 at most). Settings up to 100 do exactly what they did.

New in 1.7.4
  - Two new filter tags in the Library: 470nm (hyper color: near-natural colour with an
    infrared tint) and 850nm (deep infrared, black and white), each with its own looks.
  - A filter card: in Develop (under the look list) and in the Library's "Filter used"
    section, a line says what the photo's filter gives - the look to expect, how much
    colour is left, about how many stops it costs and what to try first.
  - Light check: for RAW photos, Develop reads the sensor's own colour balance and warns
    when the light had almost no infrared (LED or fluorescent lighting) - those photos
    come out dim and hard to white balance, and the infrared looks won't do much.

New in 1.7.3
  - Develop's histogram is now a scope with three views, like darktable's: Histogram
    (each channel drawn as its own coloured line instead of overlapping filled
    colours), Waveform (the photo from left to right, brightness going up) and RGB
    parade (red, green and blue waveforms side by side). Click the names under the
    scope to switch; Unveil remembers your choice. Waveform is the default.

New in 1.7.2
  - Canon CR3 photos (R6 Mark II) show in colour in the Library and Review: their
    thumbnails come from the camera's own JPEG inside the file (it was falling back
    to a grey copy), turned upright for portrait shots.
  - Opening a RAW photo in Develop is quicker: when you select a photo in the Library
    Unveil starts decoding it in the background, so a double-click a moment later
    opens it in about a second. The camera's own JPEG now also shows straight away
    for CR3 files while the RAW is developed.

New in 1.7.1
  - The Library can hold several folders (for example one per camera): "Add folder..."
    next to Library, "Remove..." or right-click a top folder to take it out again
    (nothing on disk is changed). Each folder shows at the top of the folder list.
    A folder already inside the library isn't added twice. Photos imported from a
    card outside the library join it as a new folder. Hot-pixel map training starts
    with all the library folders.

New in 1.7
  - Hot-pixel map for another camera: Settings > Hot-pixel map training > "Start a
    map from dark frames...". Pick a folder of RAW dark frames (body or lens cap on,
    long-exposure noise reduction off, about 5 frames at each ISO and shutter speed).
    Spots hot in most frames become "always hot"; spots that only show up in some
    settings (long exposures, high ISO) become "sometimes hot". Frames with light in
    them are left out. Every camera lives in the same map file (each by its sensor
    size), so cleaning picks the right one by itself. "Learn from the folders" then
    keeps that camera's map up to date like the D90's.
  - Map training also learns from camera JPEGs (their own list, separate from RAW).
  - Night burst: shots at different ISO or shutter speeds (auto ISO) now count by how
    noisy they are, the cleanest shot is the reference, and clipped highlights of a
    brighter shot are left out. With "merge each scene into its own photo" on,
    shots of different scenes become separate photos (name_scene2, ...).
  - Library: Refresh button (Ctrl+R) reads the folders and photos again.
  - Notifications also for Develop selected, card import and video export.

New in 1.6.5
  - Desktop notifications when long work finishes: cleaning (one set or the queue,
    with the blur-check result if it ran), Review's blur check, and hot-pixel map
    training. Clicking the notification brings Unveil to the front, and the taskbar
    button flashes too. Settings > Notifications: turn them off, set how long work
    must take before it notifies (default 30 s), only notify when Unveil isn't the
    window in front, and send a test notification.

New in 1.6.4
  - Settings > Hot-pixel map training: Unveil can keep the hot-pixel map up to date
    from your own RAW photos. "Learn from the folders" reads the photos in the chosen
    folders that it hasn't read before (they are never changed), notes their hot
    photosites, and suggests additions: only spots that keep coming back across
    several shooting sessions, and only if the suggestion also holds up on photos it
    didn't learn from. "Update the map" adds them (a backup of the old map is kept;
    "Undo last update" puts it back). Lens-cap shots at high ISO help most.

New in 1.6.3
  - A start-up window appears as soon as Unveil is launched, with a progress bar
    and a line saying what is loading (numpy and OpenCV, the cleaning engine, the
    colour engine, each tab, the GIMP link). It closes when the main window opens.
    How long each part took is written to the log.

New in 1.6.2
  - Library tab: right-click a selection of photos to set the filter for all of
    them at once (Hoya R72 / 720nm, Full spectrum, ...). The filter also sets the
    RAW white balance used when they are cleaned. A tick shows the filter they
    share; a note shows if the selection has mixed filters. Right-clicking a photo
    outside the selection picks just that photo.

New in 1.6.1
  - Library tab: after "Import from card...", the folder list on the left is read
    again from disk, so new camera folders (e.g. 106NCD90) appear right away, open
    and selected, with the folders you had open kept open. This also happens if an
    import stops part-way. If you import outside the Library folder, the Library
    folder moves up to the import folder's parent so the new photos can be seen.

New in 1.6
  - Combine tab > Night burst: several hand-held RAW shots of one scene, taken one
    after another at the same settings, become one cleaner photo. They are lined up
    on the sharpest shot (to about a tenth of a pixel) and averaged, so noise falls
    about as the square root of the number of shots without the smoothing of noise
    reduction. Moving people, cars and leaves come from the sharpest shot instead of
    ghosting; a shot of something else is left out.
    Size: Same size, 1.5x or 2x larger. The larger sizes place every red, green and
    blue photosite of every shot on a finer grid where the hand shake put it
    ("drizzle", as used for Hubble and phone night modes): real detail, nothing
    invented, no AI. Best with 8-16 shots; with few shots the colour comes from the
    same-size merge.
  - Noise reduction "High quality (slower)" (Clean tab, and after a night burst):
    non-local means for brightness. Cleaner than Normal at high ISO and keeps fine
    texture; about 5x slower.
  - Night-sky stacking: frames are no longer noise-reduced before stacking (the
    averaging does that better); the stack gets light noise reduction at the end.
  - Very large results are noise-reduced in overlapping bands (memory stays modest).

New in 1.5.5
  - Develop is quicker: the preview is worked out on several cores at once (in
    bands, as saving already was), and the per-pixel colour steps behind many
    looks (tone tables, curves, Selective Color, Black & White, Color Balance,
    the Aerochrome film map, Color/Luminosity blends) were rewritten with
    OpenCV. Same pictures as before (differences are rounding-level).
  - Fixed: looks with Hue/Saturation colour ranges could show a thin line every
    few hundred rows in saved photos (where the photo was split into bands).
  - Blur check: strong high-ISO grain no longer counts as fine detail, so a soft
    but grainy photo isn't called sharp. Older results for ISO 1600+ photos are
    re-checked quietly after Unveil starts (Keep/Delete choices are kept).

New in 1.5.4
  - Blur-check results from before faces were looked for on the upright photo
    are brought up to date quietly after Unveil starts: landscape photos just
    get a mark, portrait RAWs have their faces measured again.
  - Linux package brought up to date (its installer also copied too few files).

New in 1.5.3
  - Settings > Speed > "Use the graphics card where it's quicker": the
    edge-aware smoothing behind Develop's detail and mask tools runs on the
    graphics card (about 7x quicker for that step). Off unless you turn it on.
  - Cleaning decides by itself how many photos to do at once and how many
    cores each gets (from the computer's cores and free memory), so the
    "Parallel files" setting is gone; so is "Photos at a time" in Develop
    selected.

New in 1.5.1
  - Cleaning RAWs is faster (about a third less time per photo), and 16-bit
    TIFFs are written quicker and about 25% smaller (Deflate compression,
    which every editor reads). Opening RAWs in Develop is faster too.
  - The crash recorder no longer fills the log folder with harmless Windows
    notices, and old crash records are tidied away with old logs.

New in 1.5
  - Brush masks: Develop > Local adjustments > "+ Brush" - paint where an
    adjustment applies ([ ] size, right-click or X to erase, Ctrl+Z undo).
  - Combine: HDR merge of bracketed exposures, and Panorama (camera turned, or
    flat scans / mosaics). Night-sky stacking takes dark and flat frames.
  - Library > Similar photos: finds bursts and near-duplicates, marks the
    sharpest, and can rate the rest "rejected" (nothing is deleted).
  - Develop selected: JPEG quality, smaller sizes (e.g. 2048 px for the web),
    several photos at a time (Darktable runs in parallel). Develop > "Apply to
    more photos...". Videos: "Start here" / "End here" to save part of a clip.
  - NDVI saves get their colour scale as <name>_legend.png.
  - Smoother slider dragging on heavy looks; film grain and Aerochrome faster;
    black or tiny photos no longer trip up the Aerochrome looks.

New in 1.4
  - Night sky: Combine > Stack night-sky frames (lined up by their stars,
    satellite and plane trails removed); Develop looks "Night sky ..." (gradient
    removal, star colour, arcsinh stretch, green removal, smaller stars) and
    "Nebula ..." (HOO, Foraxx, gold-blue for dual-band filters; H-alpha mono).
  - NDVI plant-health maps for blue + IR and red + IR filters.
  - Looks for Kolari IR Chrome and Candy Chrome, and Soft/Deep Pink and Deep Gold
    foliage for 550-665nm filters; "Aerochrome by white balance" (1.3.1).
  - Film looks (1.4.1): LomoChrome Purple (ISO 100 / 400), Turquoise, Metropolis,
    Kodak Portra 400, Ektar 100, Gold 200, Fuji Velvia 50, CineStill 800T
    (with halation), Ilford HP5 and Kodak Tri-X black and white, with film grain.
  - New filter tags: 550nm, IR Chrome, Candy Chrome, Blue + IR, Red + IR,
    H-alpha, dual-band.

What's in this folder
  Install_Unveil.bat    Windows setup (see above)          install.sh / uninstall.sh  Linux
  Start_Unveil.bat      start Unveil (no console window)
  Unveil.pyw            the program            unveil\  its windows and tabs
  tools\Run_Unveil_debug.bat  start Unveil with a console log (unveil_console.log) for problems
  tools\Edit_wording.bat      change Unveil's wording on a page in your browser
  tools\Run_tests.bat         self-test (a few minutes; photos and settings untouched)
  engine\               the image processing:
    ir_hotpixel_fix.py    hot-pixel cleaning engine (also works from the command line)
    ir_color.py           colour engine: looks, Aerochrome film map, Photoshop actions
    ir_astro.py           night sky: star alignment, stacking, astro Develop steps
    ir_ndvi.py            NDVI plant-health maps
    ir_redeye.py          red-eye correction
    ir_heif.py            reading HEIC and HIF photos
    ir_hdr.py             HDR: what gets brighter than white, and HDR JPEG files
    ir_xmp.py             keywords and stars inside photo files
    ir_film.py            film looks: colour shifts, grain, halation
    ir_focus.py           blur check and per-camera blur models
  hotpixels_D90.npz     the D90's hot-pixel map
  Models\               face model (blur check) and starting blur models (Models\blur)
  Actions\              free Photoshop action packs (Kolari, Rob Shea) for Develop
  setup\                the setup window (installer.ps1, window.xaml) and what does the
                        work behind it (install_unveil.py)
  requirements.txt      the Python libraries

Your settings and data
  Settings, looks, the cleaning queue, blur models and your Keep/Delete answers,
  remembered Develop settings and thumbnails live in %APPDATA%\IR Hotpixel Cleaner
  (Linux: ~/.config/ir-hotpixel-cleaner), not in this folder. A new computer starts
  with the blur models shipped in Models\blur. To bring everything across, copy that
  data folder to the same place on the new computer (Unveil closed). Ratings,
  colour labels and keywords are in .xmp files next to your photos, so they travel
  with them.
  While Unveil runs, open_work.json in the data folder holds what is open in the tabs.
  Closing Unveil removes it; after a crash it is what Unveil offers to restore.

Tabs (hover over a tab for a reminder)
  Library   browse folders; cleaned / blurry / edited status; filter tags, ratings,
            labels, keywords; search; slideshow; import from a memory card; Clean selected; Develop selected
  Clean     remove hot pixels into the output folder (photos and videos); queue; watch
  Review    blur check, missed focus, soft burst frames; Keep/Delete; train per camera
  Develop   colour a photo or video; highlight roll-off + tone equalizer; lens
            correction; spots, sensor dust, crop/straighten/perspective; local
            adjustments with masks; noise, sharpening, clarity/texture/dehaze;
            save full size; Send to GIMP and back
  Combine   blend two shots (UV + visible, IR + visible), lined up automatically
  Settings  outside programs (Darktable, GIMP, ffmpeg), GIMP plugin, data and logs,
            Self-test (checks Unveil works on this computer, also with your own photos)

Camera profiles (Develop) - any camera, e.g. Nikon D90, Canon EOS R6 Mark II (CR3)
  Lens correction and noise profiles come from darktable's install (lensfun database
  and noiseprofiles.json, found automatically; Settings shows what was found). Newer
  lensfun XML files can go in the data folder's "lensfun" folder (Settings > Open).
  Lens correction: distortion, colour fringing (off by default - visible-light data),
  vignetting; the lens is picked from the photo's EXIF, or choose it.
  Flat field: Make flat field... from shots of an evenly lit target with the same
  lens / filter / focal length / aperture - removes IR hotspots and vignetting. Check for a
  hotspot makes them for all apertures at once; Automatic picks the one that fits the photo.
  Learn from my photos makes them without test shots, from 20 or more ordinary photos.
  Noise reduction measures each photo's own noise (shaped by the camera's profile
  at its ISO), so strength 50 means the same on every camera and ISO.

Highlights and tone equalizer (Develop)
  RAW photos are developed with 2 stops of room above white. Tone curve: Clip (as
  before), Sigmoid (darktable-style roll-off: mid-grey stays, highlights keep detail
  and colour) or Soft highlights. Tone equalizer: brighten / darken by brightness
  zone through an edge-aware mask.

Local adjustments (Develop)
  + Gradient / + Ellipse: drag on the photo; + Range only: by brightness, a channel
  (e.g. blue for an IR sky), hue or saturation. Each has exposure, contrast,
  highlights, shadows, saturation, hue, temperature, tint, clarity, dehaze and
  sharpness, and a colour and a look of its own. Masks follow crop and perspective. Show mask
  paints them red. "Find all parts of the photo" makes the masks for you.

Spots, dust and crop (Develop)
  Spots and dust: click "Remove spots", then click each spot (Heal, Clone, or Dust
  shadow, which keeps the detail underneath). "Find spots" makes faint dust stand
  out. A dust map (Make dust map..., from 10+ photos of plain sky at f/11 or
  smaller) lets "Remove sensor dust automatically" clean every photo from that
  camera, including in Develop selected. Works with any camera and photo size;
  each camera/size gets its own map.
  Red eyes: click "Fix red eyes", then click each pupil. If the circle doesn't fit,
  drag it or press [ and ].
  Crop and straighten: drag the box; Auto straighten levels horizons; Vertical /
  Horizontal tilt and Auto upright fix converging lines (keystone).
  Saving: TIFF/PNG are 16-bit for GIMP, Photoshop, Krita, Affinity... ;
  "Layers for GIMP / Krita (.ora)" keeps the finished photo, the photo before the
  look, the photo without spot removal and the removed spots as layers.

Videos (AVI, MOV, MP4)
  Clean the video in the Clean tab, then open it in Develop (the cleaned copy is
  used automatically). The Frame slider picks which moment you see; Save video
  as... gives every frame the same look, measured once over the whole clip so the
  colours don't flicker. With ffmpeg: H.264 MP4 with sound; without: no sound.

Your original photos are never changed. Deleting in Review only sends cleaned
copies to the Recycle Bin.

Credits
  Face detection: YuNet, copyright (c) 2020 Shiqi Yu, MIT licence (see
  Models/face_detection_yunet_LICENSE.txt). AI noise reduction (a download, not in
  this folder): NIND denoise by Benoit Brummer (UCLouvain), GPL-3.0, packaged by the
  darktable project. Recognising people, if turned on:
  SFace, by Yaoyao Zhong and others, from OpenCV Zoo, Apache 2.0 licence.
  Maps: Natural Earth (public domain)
  and, if turned on, (c) OpenStreetMap contributors (openstreetmap.org/copyright).
  Sky masks: YOLO26 by Ultralytics, one of the two trained further for Unveil, AGPL-3.0
  (Models/sky_yolo26s_LICENSE.txt), with photos from Open Images (CC BY 2.0). Subject
  masks: Silueta / U-2-Net. Object masks: Segment Anything 2.1 by Meta. Both Apache 2.0.
  HEIC and HIF photos: pillow-heif (BSD-3-Clause) with libheif and libde265 (LGPL-3.0)
  and x265 (GPL-2.0 or later), installed from PyPI.
  README.md lists the other sources.
  Unveil is not affiliated with or endorsed by Kolari Vision, LifePixel, Rob Shea,
  Adobe or anyone else it names; the names only describe a filter, method or style.
