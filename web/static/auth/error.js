// auth/callback refused: the reason code (from a fixed list, set by the server) becomes a sentence.
import { t } from './common.js';

const KNOWN = ['not_invited', 'member_disabled', 'email_mismatch', 'issuer_mismatch', 'invitation_invalid', 'state_mismatch',
  'login_expired', 'unknown_provider', 'denied', 'rate_limited', 'not_configured'];
const reason = document.body.dataset.reason || '';
const key = KNOWN.includes(reason) ? reason : 'other';
document.getElementById('title').textContent = t(`auth.reason.${key}.title`);
document.getElementById('message').textContent = t(`auth.reason.${key}.text`);
