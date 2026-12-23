/* FenestraOne - "Take a Tour"
   Load from _tour_script.html:
   <script src=".../js/tour.js" data-user="<id>" defer></script>
   - A popup at the top of every page asks whether to take the tour, until "Never ask again".
   - "Take a Tour" button replays it at any time; ?tour=1 forces it. */
(function () {
  'use strict';

  var tag = document.currentScript;
  if (!tag || !tag.dataset.user) return;
  var USER = tag.dataset.user;

  /* A step is [target, title, text].
     target: CSS selector, '~words' (finds a title/button/link by its text), or '' (centred card). */
  var FLOW = 'Lead \u2192 Configure \u2192 Quote \u2192 Survey \u2192 Sales Order \u2192 Manufacturing \u2192 Installation \u2192 Service';
  var MENU = ['#navDrawerToggle', 'Menu', 'Open this to move between Leads, Quotes, Surveys, Sales Orders, Manufacturing, Installations, Service Tickets and Settings.'];
  var REPLAY = ['#f1TourBtn', 'Need this again?', 'Press Take a Tour on any page to replay its steps.'];

  function about(title, text) { return ['', title, text]; }
  function then(text) { return ['', 'What to do next', text]; }

  /* [address pattern, key, steps] */
  var PAGES = [
    [/^\/home$/, 'home', [
      about('Welcome to FenestraOne', 'One job travels through these stages: ' + FLOW + '. This tour shows where to begin.'),
      ['.topbar-logo', 'Back to Dashboard', 'The logo brings you back here from any page.'],
      MENU,
      ['.app-main a[href$="/leads/new"]', 'Step 1: New Lead', 'Every job starts here. Press it when a customer makes an enquiry.'],
      ['~The Journey', 'Where every project is', 'Shows how many projects are at each stage right now.'],
      ['~Needs you now', 'Your to-do list', 'Items waiting for your action. Start your day here.'],
      ['~Pipeline value', 'Money in progress', 'The value of work that is moving through the stages.'],
      ['.topbar-nav a[href*="/settings"]', 'Set up once', 'Under Settings and the menu, add your branding, pricing and team before sending quotes.'],
      then('Press + New Lead and record your first enquiry.')
    ]],
    [/^\/leads\/new$/, 'lead-new', [
      about('Stage 1: capture the enquiry', 'Record who asked, what they want and where they came from.'),
      ['.app-main form', 'Enquiry details', 'Fill in the name, a phone number or email, the product interest and the source.'],
      ['~Capture Lead', 'Save it', 'Saves the enquiry and opens the lead.'],
      ['~Cancel', 'Leave without saving', 'Returns to the list of leads.'],
      then('After saving, contact the customer, then mark the lead Qualified.')
    ]],
    [/^\/leads\/pipeline$/, 'pipeline', [
      about('Lead Pipeline', 'The same leads as cards, grouped by status.'),
      ['.kanban-card-title', 'A lead card', 'Open a card to work on that lead.'],
      ['~List view', 'Table view', 'Switch back to the list.'],
      ['~New Lead', 'Add a lead', 'Record a new enquiry.']
    ]],
    [/^\/leads$/, 'leads', [
      about('Leads', 'All enquiries are listed here. Lead is the first stage of a job.'),
      ['~New Lead', 'Add a lead', 'Record a new enquiry.'],
      ['~Pipeline view', 'Pipeline view', 'See leads as cards grouped by status.'],
      ['~All', 'Filters', 'Narrow the list by status or by source.'],
      ['.app-main table, .app-main .empty-state', 'Your leads', 'Each row shows customer, contact, source, status and owner. Press View to open one.'],
      then('Open a lead, note your call, then mark it Qualified.')
    ]],
    [/^\/leads\/\d+$/, 'lead', [
      about('Working a lead', 'Follow up, record what was said, qualify, then configure the product.'),
      ['~Contact', 'Customer details', 'Who the customer is and how to reach them.'],
      ['~Mark Contacted', 'Contacted', 'Press after you have spoken to the customer.'],
      ['~Follow Up', 'Follow up', 'Marks that you need to get back to them.'],
      ['~Assign', 'Owner', 'Choose who is responsible for this lead.'],
      ['~Log interaction', 'Activity log', 'Record calls, emails and messages so anyone can see the history.'],
      ['~Mark Qualified', 'Qualify', 'Press when the enquiry is real. This unlocks configuration and fixes the Job ID.'],
      ['~Move to Nurture', 'Not ready yet', 'Keeps the lead for later.'],
      ['~Mark Lost', 'Lost', 'Closes a lead that will not go ahead.'],
      ['~Open Configuration', 'Next stage: configure', 'Opens the project where you design each window or door.'],
      ['~View Timeline', 'Timeline', 'Every event on this job in date order.'],
      then('Mark the lead Qualified, then press Open Configuration.')
    ]],
    [/^\/customers$/, 'customers', [
      about('Customers', 'Everyone you have dealt with, with their contact details.'),
      ['.app-main table, .app-main .empty-state', 'Customer list', 'Press View to see one customer and their leads.']
    ]],
    [/^\/projects\/\d+(\/facade)?$/, 'project', [
      about('Project', 'A project holds all windows and doors for one job.'),
      ['.app-main h1', 'Job', 'Check you are on the right customer.'],
      ['~Add', 'Add a unit', 'Add each window or door that the customer needs.'],
      ['.app-main a[href*="/edit"]', 'Open the designer', 'Design a unit: size, material, glazing and hardware.'],
      then('Design every unit, then create the quote.')
    ]],
    [/^\/projects\/\d+\/windows\/\d+\/edit$/, 'designer', [
      about('Stage 2: design the product', 'Set the size, split the frame into panes, pick materials and save.'),
      ['~Templates', 'Start from a style', 'Pick a ready-made layout instead of drawing from nothing.'],
      ['#tlSelect', 'Select', 'Click a pane to change it.'],
      ['#tlVSplit', 'Split upright', 'Adds a vertical divider (mullion).'],
      ['#tlHSplit', 'Split across', 'Adds a horizontal divider (transom).'],
      ['#tlMerge', 'Join panes', 'Removes a divider.'],
      ['#foProductType', 'Product type', 'Window, Door, Roof, Garage or Grill.'],
      ['#foGlazing', 'Glazing', 'Choose the glass.'],
      ['#foSecurity', 'Security rating', 'Some ratings need Steel or Aluminium.'],
      ['#foFire', 'Fire rating', 'Choose only if the site needs it.'],
      ['#btnUndo', 'Undo', 'Take back the last change.'],
      ['~Save', 'Save', 'Saves the design. A message appears if a combination is not allowed.'],
      then('Save, go back to the project and create the quote.')
    ]],
    [/^\/\d+\/(builder|gallery|review|configurator)$/, 'quote-builder', [
      about('Stage 3: build the quote', 'Add the products for this customer and check the total.'),
      ['~Customer', 'Customer', 'Who this quote is for.'],
      ['~Pick from Gallery', 'Gallery', 'Choose a ready product.'],
      ['~Configurator', 'Configurator', 'Or design a product to measure.'],
      ['~Add to Quotation', 'Add it', 'Puts this product on the quote.'],
      ['~Summary', 'Total', 'Check the amount before you continue.']
    ]],
    [/^\/quotations$/, 'quotes', [
      about('Quotations', 'Every quote with its version, status, total and validity date.'),
      ['~All', 'Filters', 'Show quotes by status.'],
      ['.app-main table, .app-main .empty-state', 'Quote list', 'Press View to open a quote.'],
      ['~Merge Quotes', 'Merge', 'Combine draft quotes into one.'],
      then('Open a Draft quote, check it and send it.')
    ]],
    [/^\/quotations\/\d+$/, 'quote', [
      about('One quote', 'Check it, send it, record the customer\'s answer, then raise the order.'),
      ['~Edit Items', 'Change items', 'Add, remove or change products.'],
      ['.app-main table', 'Price breakdown', 'Check each line and the total.'],
      ['~Override line prices', 'Adjust prices', 'Change a price by hand if needed.'],
      ['~Attachments', 'Attachments', 'Add drawings or photos for the customer.'],
      ['~Download PDF', 'PDF', 'Download the quote to view or share.'],
      ['~Send Quotation', 'Send', 'Sends the quote to the customer.'],
      ['~Accept', 'Customer said yes', 'Records acceptance and moves the job on.'],
      ['~Mark Lost', 'Customer said no', 'Closes the quote.'],
      ['~Raise Order', 'Next stage: order', 'Creates the Sales Order from this quote.'],
      then('Send the quote. After acceptance, do the site survey and raise the order.')
    ]],
    [/^\/surveys$/, 'surveys', [
      about('Stage 4: site surveys', 'Measure the site before anything is made.'),
      ['~All', 'Filters', 'Show surveys by status.'],
      ['.app-main table, .app-main .empty-state', 'Survey list', 'Shows surveyor, date and status. Press View to open one.']
    ]],
    [/^\/surveys\/\d+$/, 'survey', [
      about('Survey', 'Record the real sizes and compare them with the quoted sizes.'),
      ['~Assign surveyor', 'Schedule', 'Choose who visits and when.'],
      ['~Add opening', 'Openings', 'Add each opening measured on site.'],
      ['.app-main table', 'Measurements', 'Width, height, depth and any issues.'],
      ['.app-main input[type="file"]', 'Photos', 'Upload site photos.'],
      ['~Save notes', 'Notes', 'Keep site notes.'],
      ['~Submit survey report', 'Submit', 'Send the measurements for review.'],
      ['~Approve survey', 'Approve', 'Confirms the sizes.'],
      ['~Return job to Quote', 'Price changed', 'Sends the job back to be re-quoted.'],
      ['~Create Sales Order', 'Next stage', 'Creates the order.'],
      ['~Survey report PDF', 'Report', 'Download the survey.'],
      then('Submit, approve, then create the Sales Order.')
    ]],
    [/^\/orders$/, 'orders', [
      about('Stage 5: sales orders', 'Jobs the customer has agreed to.'),
      ['~All', 'Filters', 'Show orders by status.'],
      ['.app-main table, .app-main .empty-state', 'Order list', 'Shows total and promised delivery. Press View to open one.']
    ]],
    [/^\/orders\/\d+$/, 'order', [
      about('One order', 'Confirm it, then follow manufacturing and installation from here.'),
      ['~Timeline', 'Dates', 'Where the order is and when each part happens.'],
      ['~Confirm', 'Confirm', 'Confirms the order so production can start.'],
      ['~Manufacturing', 'Production jobs', 'Each opening being made, with its status.'],
      ['~Installation', 'Installation', 'The fitting visit for this order.'],
      ['~Schedule Installation', 'Book the fitter', 'Choose the installer and date.'],
      ['~Cancel Order', 'Cancel', 'Use only if the job is called off.'],
      then('Confirm the order, then open Manufacturing.')
    ]],
    [/^\/manufacturing$/, 'manufacturing', [
      about('Stage 6: manufacturing', 'Everything being made in the workshop.'),
      ['~All', 'Filters', 'Show jobs by status.'],
      ['.app-main table, .app-main .empty-state', 'Job list', 'Shows stage, status and dates. Press View to open a job.']
    ]],
    [/^\/manufacturing\/\d+$/, 'job', [
      about('Production job', 'Track one opening from start to finish.'),
      ['~Production Flow', 'Stages', 'Shows how far the job has reached.'],
      ['~Job Details', 'What to make', 'Size, material and hardware.'],
      ['~Profile Codes', 'Material used', 'Profiles, quantities and lengths.'],
      ['~Start Production', 'Start', 'Press when work begins.'],
      ['~Move to Selected Stage', 'Move stage', 'Update progress.'],
      ['~Mark as Completed', 'Finish', 'Press when the product is ready.'],
      ['~Export PDF', 'For the workshop', 'Download the specification.'],
      then('When completed, book the installation from the order.')
    ]],
    [/^\/installations$/, 'installations', [
      about('Stage 7: installation', 'Fitting visits, both waiting and booked.'),
      ['~Ready to Schedule', 'Ready to book', 'Orders waiting for a fitting date.'],
      ['~All Installations', 'All visits', 'Status, installer and date.'],
      ['.app-main table, .app-main .empty-state', 'Open a visit', 'Open a row to see the site and update it.']
    ]],
    [/^\/installations\/\d+$/, 'installation', [
      about('Installation visit', 'Everything the installer needs on site.'),
      ['~Site Details', 'Where to go', 'Address, contact and date.'],
      ['~Openings', 'What to fit', 'Update each opening as you work.'],
      ['~Site Photos', 'Photos and notes', 'Upload photos before and after.'],
      ['~Save notes', 'Save', 'Keep notes about the visit.'],
      then('Complete every opening to finish the job.')
    ]],
    [/^\/amc\/tickets$/, 'tickets', [
      about('Stage 8: service', 'Problems and service requests after installation.'),
      ['~Raise a Ticket', 'New ticket', 'Record a new problem.'],
      ['~All statuses', 'Filters', 'Show tickets by status.'],
      ['.app-main table, .app-main .empty-state', 'Ticket list', 'Shows type, priority and status. Press View to open one.']
    ]],
    [/^\/amc\/tickets\/\d+$/, 'ticket', [
      about('One ticket', 'Plan the visit, talk to the customer and close the problem.'),
      ['~Ticket Details', 'The problem', 'What was reported.'],
      ['~Save Priority', 'Priority', 'Set how urgent it is.'],
      ['~Save Schedule', 'Visit date', 'Book the service visit.'],
      ['~Messages', 'Messages', 'Reply to the customer here.'],
      ['~Start', 'Start work', 'Press when the visit begins.'],
      ['~Mark Resolved', 'Resolved', 'Record that it is fixed.'],
      ['~Close Ticket', 'Close', 'Finishes the ticket.'],
      ['~Summary PDF', 'Summary', 'Download the ticket history.']
    ]],
    [/^\/calendar$/, 'calendar', [
      about('Calendar', 'Booked work by date.'),
      ['~Today', 'Today', 'Jump to the current month.'],
      ['~Next', 'Change month', 'Move forward or back.'],
      ['.app-main table, .app-main .empty-state', 'Entries', 'Date, type and details.']
    ]],
    [/^\/reports(\/prd)?$/, 'reports', [
      about('Reports', 'Figures from your own data.'),
      ['~Lead', 'Leads', 'Where enquiries come from.'],
      ['~Quote', 'Quotes', 'How quotes are performing.'],
      ['~Pipeline', 'Pipeline', 'Jobs at each stage.'],
      ['~Revenue', 'Revenue', 'Value of confirmed orders.']
    ]],
    [/^\/settings\/team$/, 'team', [
      about('Your team', 'Give your colleagues access.'),
      ['.app-main table', 'Members', 'Who has access and their role.'],
      ['~Generate link', 'Invite', 'Create a joining link and send it.'],
      ['~Add member', 'Add directly', 'Create an account yourself.']
    ]],
    [/^\/settings\/company$/, 'branding', [
      about('Branding', 'Your name and logo appear on quotes.'),
      ['.app-main form', 'Company details', 'Fill these in once.'],
      ['~Upload', 'Logo', 'Upload your logo.'],
      ['~Save changes', 'Save', 'Keep your changes.']
    ]],
    [/^\/settings\/pricing$/, 'pricing', [
      about('Pricing', 'Quotes are calculated from these rates, so set them first.'),
      ['~Base price', 'Base prices', 'Price by product type and material.'],
      ['~Add-on prices', 'Add-ons', 'Price of each extra.'],
      ['~delivery', 'Other charges', 'Installation, delivery, discount and margin.'],
      ['~Save', 'Save', 'Keep your rates.']
    ]],
    [/^\/settings\//, 'settings', [
      about('Settings', 'Set up your workspace.'),
      ['.app-main form, .app-main table', 'Details', 'Change what you need, then save.']
    ]],
    [/^\/portal\/?$/, 'portal', [
      about('Welcome', 'Here you follow your job, approve your quote, download papers and ask for help.'),
      ['~My Job', 'Your job', 'See which stage it has reached and what happens next.'],
      ['~My Quotes', 'Quotes', 'Review, approve or reject.'],
      ['~Documents', 'Documents', 'Download your paperwork.'],
      ['~Invoices', 'Invoices', 'See and download invoices.'],
      ['~Support Tickets', 'Support', 'Report a problem and follow it.'],
      ['~My Account', 'Account', 'Your details and message preferences.'],
      then('Open My Quotes to see your quote.')
    ]],
    [/^\/portal\/quotes$/, 'portal-quotes', [
      about('Your quotes', 'Read the quote, then approve or reject it.'),
      ['~View quote', 'Read it', 'Opens the full quote.'],
      ['~Download PDF', 'Keep a copy', 'Download the quote.'],
      ['~Approve', 'Approve', 'Press to go ahead.'],
      ['~Reject', 'Reject', 'Press if it is not right, then confirm.']
    ]],
    [/^\/portal\/jobs\/\d+$/, 'portal-job', [
      about('Your job', 'The stages from enquiry to completion.'),
      ['.app-main li.done, .app-main li.current, .app-main .done, .app-main .current', 'Progress', 'Shows what is done and where you are now.'],
      ['~Next step', 'Next step', 'What happens next.'],
      ['~Key dates', 'Dates', 'Visits and delivery dates.'],
      ['~Documents', 'Documents', 'Your paperwork.']
    ]],
    [/^\/portal\/tickets/, 'portal-tickets', [
      about('Support', 'Report a problem and follow the replies.'),
      ['~New Ticket', 'New ticket', 'Describe the problem and add photos.'],
      ['.app-main table, .app-main form', 'Your tickets', 'Open one to read and reply.']
    ]],
    [/^\/portal\/documents$/, 'portal-documents', [
      about('Documents', 'All your paperwork in one place.'),
      ['~Invoices', 'Invoices', 'Payments and invoice downloads.']
    ]]
  ];

  function pageFor(path) {
    for (var i = 0; i < PAGES.length; i++) {
      if (PAGES[i][0].test(path)) return { key: PAGES[i][1], steps: PAGES[i][2] };
    }
    return { key: path.replace(/\d+/g, 'n'), steps: [
      about('This page', 'These are the main things you can do here.'), MENU,
      ['.app-main table', 'List', 'Each row is one record.'],
      ['.app-main form', 'Form', 'Fill in the details and save.']
    ] };
  }

  var page = pageFor(window.location.pathname);
  var offKey = 'f1tour3:' + USER + ':off';

  function read(key) {
    try { return window.localStorage.getItem(key); } catch (e) { return null; }
  }
  function write(key, value) {
    try { window.localStorage.setItem(key, value || '1'); } catch (e) { /* storage blocked */ }
  }
  function onScreen(el) {
    var r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && r.right > 0 && r.left < window.innerWidth &&
      window.getComputedStyle(el).visibility !== 'hidden';
  }
  function find(target) {
    if (!target) return null;
    var byText = target.charAt(0) === '~';
    var words = byText ? target.slice(1).toLowerCase() : '';
    var selector = byText
      ? '.app-main h1, .app-main h2, .app-main h3, .app-main h4, .app-main button, .app-main summary, ' +
        '.app-main a, .app-main .ui-card-title, .app-main .hm-card-title, .app-main .section-title, ' +
        '.app-main .portal-section-title'
      : target;
    if (!document.querySelector('.app-main')) selector = selector.replace(/\.app-main/g, 'body');
    var list = document.querySelectorAll(selector);
    for (var i = 0; i < list.length; i++) {
      if (byText && list[i].textContent.toLowerCase().indexOf(words) === -1) continue;
      if (onScreen(list[i])) return list[i];
    }
    return null;
  }

  var steps = [], at = 0, shield, ring, tip, prompt, styled = false;

  function make(name, parent, cls, text) {
    var el = document.createElement(name);
    if (cls) el.className = cls;
    if (text) el.textContent = text;
    if (parent) parent.appendChild(el);
    return el;
  }

  function build() {
    if (styled) return;
    styled = true;
    make('style', document.head, '',
      '.f1t-shield{position:fixed;inset:0;z-index:10000}' +
      '.f1t-tip.f1t-ask{top:calc(env(safe-area-inset-top,0px) + 14px);left:50%;transform:translateX(-50%);width:min(440px,calc(100vw - 24px));border:2px solid #c47a2c;border-top-width:8px;text-align:center;box-shadow:0 20px 50px rgba(20,30,46,.45);animation:f1t-drop .45s ease-out,f1t-float 2.4s ease-in-out .45s infinite}' +
      '.f1t-tip.f1t-ask:hover,.f1t-tip.f1t-ask:focus-within{animation:none}' +
      '.f1t-ask h4{font-size:18px}' +
      '.f1t-ask .f1t-row{justify-content:center}' +
      '@keyframes f1t-drop{from{opacity:0;transform:translate(-50%,-120%)}to{opacity:1;transform:translate(-50%,0)}}' +
      '@keyframes f1t-float{0%,100%{transform:translate(-50%,0)}50%{transform:translate(-50%,7px)}}' +
      '@media (prefers-reduced-motion:reduce){.f1t-tip.f1t-ask{animation:none}}' +
      '.f1t-ring{position:fixed;z-index:10001;border:3px solid #c47a2c;border-radius:10px;box-shadow:0 0 0 9999px rgba(20,30,46,.55);pointer-events:none;transition:all .25s}' +
      '.f1t-tip{position:fixed;z-index:10002;width:min(340px,calc(100vw - 24px));background:#fff;color:#1f2937;border-radius:12px;box-shadow:0 18px 40px rgba(20,30,46,.3);padding:16px 18px;font-size:13px}' +
      '.f1t-tip h4{margin:6px 0;font-size:15px;color:#141e2e}' +
      '.f1t-tip p{margin:0 0 14px;color:#475569;line-height:1.45}' +
      '.f1t-count{font-size:11px;font-weight:600;color:#a86420}' +
      '.f1t-row{display:flex;justify-content:space-between;align-items:center;gap:8px}' +
      '.f1t-tip button{font:inherit;font-size:12px;font-weight:600;cursor:pointer;border-radius:8px;padding:6px 12px;border:1px solid #d8d2c7;background:#fff;color:#1f2937}' +
      '.f1t-tip button.f1t-main{background:#c47a2c;border-color:#c47a2c;color:#fff}' +
      '.f1t-tip button.f1t-link{border:0;padding:8px 0 0;color:#64748b;text-decoration:underline}' +
      '.f1t-tip button:disabled{opacity:.4;cursor:default}');
  }

  function open() {
    build();
    shield = make('div', document.body, 'f1t-shield');
    ring = make('div', document.body, 'f1t-ring');
    tip = make('div', document.body, 'f1t-tip');
    tip.setAttribute('role', 'dialog');
    tip.setAttribute('aria-modal', 'true');
    tip.count = make('div', tip, 'f1t-count');
    tip.title_ = make('h4', tip);
    tip.body_ = make('p', tip);
    var row = make('div', tip, 'f1t-row');
    var skip = make('button', row, '', 'Skip');
    var right = make('span', row);
    tip.back = make('button', right, '', 'Back');
    right.appendChild(document.createTextNode(' '));
    tip.next = make('button', right, 'f1t-main', 'Next');
    var off = make('button', tip, 'f1t-link', 'Never ask again');
    skip.type = tip.back.type = tip.next.type = off.type = 'button';
    skip.onclick = close;
    off.onclick = function () { write(offKey); close(); };
    tip.back.onclick = function () { move(-1); };
    tip.next.onclick = function () { move(1); };
  }

  function close() {
    if (!steps.length) return;
    steps = [];
    shield.remove();
    ring.remove();
    tip.remove();
    tip = null;
  }

  function dismiss() {
    if (!prompt) return;
    prompt.remove();
    prompt = null;
  }

  function ask() {
    build();
    prompt = make('div', document.body, 'f1t-tip f1t-ask');
    prompt.setAttribute('role', 'dialog');
    prompt.setAttribute('aria-label', 'Take a tour');
    make('h4', prompt, '', 'Do you want to take a tour?');
    make('p', prompt, '', 'It shows what each part does and what to do next.');
    var row = make('div', prompt, 'f1t-row');
    var no = make('button', row, '', 'No');
    var yes = make('button', row, 'f1t-main', 'Yes');
    var off = make('button', prompt, 'f1t-link', 'Never ask again');
    no.type = yes.type = off.type = 'button';
    yes.onclick = start;
    no.onclick = dismiss;
    off.onclick = function () { write(offKey); dismiss(); };
  }

  function start() {
    dismiss();
    close();
    steps = page.steps.concat([REPLAY]).map(function (s) {
      return { target: s[0], el: find(s[0]), title: s[1], text: s[2] };
    });
    at = 0;
    open();
    show();
  }

  function move(by) {
    at = Math.max(0, at + by);
    if (at >= steps.length) { close(); return; }
    show();
  }

  function show() {
    var step = steps[at];
    tip.count.textContent = 'Step ' + (at + 1) + ' of ' + steps.length;
    tip.title_.textContent = step.title;
    tip.body_.textContent = step.text +
      (step.target && !step.el ? ' (This is not on screen yet; it appears on this page when it applies.)' : '');
    tip.back.disabled = at === 0;
    tip.next.textContent = at === steps.length - 1 ? 'Finish' : 'Next';
    if (step.el) step.el.scrollIntoView({ block: 'center', inline: 'nearest' });
    place();
    tip.next.focus({ preventScroll: true });
  }

  function place() {
    if (!steps.length) return;
    var vw = window.innerWidth, vh = window.innerHeight;
    if (!steps[at].el) {
      ring.style.cssText = 'top:50%;left:50%;width:0;height:0;border:0';
      tip.style.top = Math.max((vh - tip.offsetHeight) / 2, 12) + 'px';
      tip.style.left = Math.max((vw - tip.offsetWidth) / 2, 12) + 'px';
      return;
    }
    ring.style.border = '';
    var r = steps[at].el.getBoundingClientRect();
    var top = Math.max(r.top - 6, 4);
    ring.style.top = top + 'px';
    ring.style.left = (r.left - 6) + 'px';
    ring.style.width = (r.width + 12) + 'px';
    ring.style.height = Math.max(Math.min(r.bottom + 6, vh - 4) - top, 0) + 'px';
    var w = tip.offsetWidth, h = tip.offsetHeight;
    var y = r.bottom + 16;
    if (y + h > vh - 12) y = r.top - h - 16;
    if (y < 12) y = vh - h - 12;
    tip.style.top = y + 'px';
    tip.style.left = Math.max(12, Math.min(r.left + r.width / 2 - w / 2, vw - w - 12)) + 'px';
  }

  function addButton() {
    var btn = make('button', null, '', 'Take a Tour');
    btn.type = 'button';
    btn.id = 'f1TourBtn';
    btn.style.cssText = 'font:inherit;font-size:12px;font-weight:600;cursor:pointer;border-radius:999px;' +
      'padding:5px 12px;border:1px solid #c47a2c;background:#1f2d43;color:#f3c68f;white-space:nowrap';
    btn.onclick = start;
    var bar = document.querySelector('.topbar-user');
    if (bar) {
      bar.insertBefore(btn, bar.firstChild);
    } else {
      btn.style.cssText += ';position:fixed;right:16px;bottom:16px;z-index:9999';
      document.body.appendChild(btn);
    }
  }

  document.addEventListener('keydown', function (e) {
    if (!steps.length) return;
    if (e.key === 'Escape') close();
    if (e.key === 'ArrowRight') move(1);
    if (e.key === 'ArrowLeft') move(-1);
  });
  window.addEventListener('resize', place);
  window.addEventListener('scroll', place, true);

  function init() {
    addButton();
    var forced = /[?&]tour=1\b/.test(window.location.search);
    if (forced) {
      window.setTimeout(start, 500);
    } else if (!read(offKey)) {
      window.setTimeout(ask, 500);
    }
  }

  if (document.readyState === 'complete') init();
  else window.addEventListener('load', init);
})();