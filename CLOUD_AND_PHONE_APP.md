# Cloud link and phone app

CodeGuard has two modes:

- **Laptop offline mode:** use `Start_CodeGuard_Offline.bat`. The server runs on this laptop and the laptop can scan without internet.
- **Phone/cloud mode:** deploy this repository as a Render web service. Render provides an HTTPS link that works while the laptop is off. Friends can open that link on a phone and install it from their browser menu.

## Cloud privacy behavior

In hosted mode, Python or Java source submitted for scanning is sent to the CodeGuard server. The server analyzes the request and does not save the submitted source. Scan history is disabled in cloud mode so one visitor cannot see another visitor's history. Users should scan code they are allowed to share and should avoid private keys, passwords, or confidential code in a public demo.

## Deploy from GitHub

1. Push the latest project files, including `render.yaml`, `requirements-cloud.txt`, `manifest.webmanifest`, `service-worker.js`, and `icon.svg`, to the GitHub repository.
2. Sign in to Render using your own account and connect that repository as a new web service. Select the repository's `render.yaml` blueprint.
3. Wait for deployment and open the HTTPS URL Render gives you. Test the landing page and a sample scan.
4. Share the HTTPS URL with friends. They can use the site in a mobile browser. On Android Chrome, use the browser menu and choose **Install app** or **Add to Home screen**. On iPhone Safari, use **Share → Add to Home Screen**.

The phone app uses internet to reach the hosted analyzer. Your laptop does not need to be on. The separate offline launcher continues to run on your laptop without the cloud service.

Render's free web services sleep after 15 minutes without requests and can take about a minute to wake. The link still works after waking, but it may not open instantly. Keeping the service always on may require a paid plan; check the current hosting terms before choosing one. [Render free-service details](https://render.com/docs/free).

