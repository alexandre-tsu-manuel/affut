// English catalogue of the page: one file per area (the module that uses it), each a flat object { 'key': 'text' }.
// A key is written `<area>.<name>` in the code: t('cards.price'). See web/static/js/i18n.js for the format.
import common from './en/common.js';
import page from './en/page.js';
import auth from './en/auth.js';
import lang from './en/lang.js';
import util from './en/util.js';
import app from './en/app.js';
import cards from './en/cards.js';
import listkeep from './en/listkeep.js';
import ui from './en/ui.js';
import store from './en/store.js';
import search from './en/search.js';
import statuslog from './en/statuslog.js';
import contact from './en/contact.js';
import ratingview from './en/ratingview.js';
import journey from './en/journey.js';
import journeyview from './en/journeyview.js';
import dests from './en/dests.js';
import series from './en/series.js';
import survival from './en/survival.js';
import raillines from './en/raillines.js';
import filters from './en/filters.js';
import filtersview from './en/filtersview.js';
import panel from './en/panel.js';
import scoring from './en/scoring.js';
import dupreview from './en/dupreview.js';
import gloss from './en/gloss.js';
import dealview from './en/dealview.js';
import deal from './en/deal.js';
import mapview from './en/mapview.js';
import mapcluster from './en/mapcluster.js';
import market from './en/market.js';
import compare from './en/compare.js';
import compareview from './en/compareview.js';
import charts from './en/charts.js';
import duo from './en/duo.js';
import duoview from './en/duoview.js';
import questions from './en/questions.js';
import questionsview from './en/questionsview.js';
import accountview from './en/accountview.js';
import settingsview from './en/settingsview.js';
import setupview from './en/setupview.js';
import assistantview from './en/assistantview.js';
import custom from './en/custom.js';
import customview from './en/customview.js';
import household from './en/household.js';
import logo from './en/logo.js';
import server from './en/server.js';
import ext from './en/ext.js';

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
