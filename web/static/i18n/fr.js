// French catalogue of the page: one file per area (the module that uses it), each a flat object { 'key': 'text' }.
// A key is written `<area>.<name>` in the code: t('cards.price'). See web/static/js/i18n.js for the format.
import common from './fr/common.js';
import page from './fr/page.js';
import auth from './fr/auth.js';
import lang from './fr/lang.js';
import util from './fr/util.js';
import app from './fr/app.js';
import cards from './fr/cards.js';
import listkeep from './fr/listkeep.js';
import ui from './fr/ui.js';
import store from './fr/store.js';
import search from './fr/search.js';
import statuslog from './fr/statuslog.js';
import contact from './fr/contact.js';
import ratingview from './fr/ratingview.js';
import journey from './fr/journey.js';
import journeyview from './fr/journeyview.js';
import dests from './fr/dests.js';
import series from './fr/series.js';
import survival from './fr/survival.js';
import raillines from './fr/raillines.js';
import filters from './fr/filters.js';
import filtersview from './fr/filtersview.js';
import panel from './fr/panel.js';
import scoring from './fr/scoring.js';
import dupreview from './fr/dupreview.js';
import gloss from './fr/gloss.js';
import dealview from './fr/dealview.js';
import deal from './fr/deal.js';
import mapview from './fr/mapview.js';
import mapcluster from './fr/mapcluster.js';
import market from './fr/market.js';
import compare from './fr/compare.js';
import compareview from './fr/compareview.js';
import charts from './fr/charts.js';
import duo from './fr/duo.js';
import duoview from './fr/duoview.js';
import questions from './fr/questions.js';
import questionsview from './fr/questionsview.js';
import accountview from './fr/accountview.js';
import settingsview from './fr/settingsview.js';
import setupview from './fr/setupview.js';
import assistantview from './fr/assistantview.js';
import custom from './fr/custom.js';
import customview from './fr/customview.js';
import household from './fr/household.js';
import logo from './fr/logo.js';
import server from './fr/server.js';
import ext from './fr/ext.js';

export default Object.freeze({
  common,
  page,
  auth,
  lang,
  util,
  app,
  cards,
  listkeep,
  ui,
  store,
  search,
  statuslog,
  contact,
  ratingview,
  journey,
  journeyview,
  dests,
  series,
  survival,
  raillines,
  filters,
  filtersview,
  panel,
  scoring,
  dupreview,
  gloss,
  dealview,
  deal,
  mapview,
  mapcluster,
  market,
  compare,
  compareview,
  charts,
  duo,
  duoview,
  questions,
  questionsview,
  accountview,
  settingsview,
  setupview,
  assistantview,
  custom,
  customview,
  household,
  logo,
  server,
  ext,
});
