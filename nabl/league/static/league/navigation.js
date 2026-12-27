const navigation = document.getElementById('site-nav');
const menuToggle = document.querySelector('.menu-toggle');
const narrowScreen = window.matchMedia('(max-width: 680px)');
const menus = document.querySelectorAll('.site-header details');

function setNavigationOpen(open) {
  navigation.dataset.open = String(open);
  menuToggle.setAttribute('aria-expanded', String(open));
}

function updateNavigationLayout() {
  menuToggle.hidden = !narrowScreen.matches;
  setNavigationOpen(!narrowScreen.matches);
}

menuToggle.addEventListener('click', () => {
  setNavigationOpen(menuToggle.getAttribute('aria-expanded') !== 'true');
});
narrowScreen.addEventListener('change', updateNavigationLayout);
updateNavigationLayout();

for (const menu of menus) {
  menu.addEventListener('toggle', () => {
    if (menu.open) {
      for (const other of menus) {
        if (other !== menu) other.open = false;
      }
    }
  });
  menu.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.open) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });
}
