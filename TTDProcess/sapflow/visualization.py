import dash
from dash import dcc, html, Input, Output, State
import plotly.graph_objects as go
import pandas as pd
import numpy as np
from typing import Optional, Tuple, List
import base64
import io

def outlier_detection(df: Optional[pd.DataFrame] = None) -> dash.Dash:
    """
    Interface interactive pour la détection et la suppression des valeurs aberrantes.
    
    Args:
        df (Optional[pd.DataFrame]): DataFrame initial contenant les données (optionnel)
    
    Returns:
        dash.Dash: Application Dash pour la détection des valeurs aberrantes
    """
    app = dash.Dash(__name__)
    
    # État initial
    if df is None:
        df = pd.DataFrame({'TIMESTAMP': [], 'dummy': []})
    
    app.layout = html.Div([
        html.H1("Détection et suppression des valeurs aberrantes pour le flux de sève"),
        
        html.Div([
            # Zone d'importation de fichier
            html.Div([
                dcc.Upload(
                    id='upload-data',
                    children=html.Div([
                        'Glissez-déposez ou ',
                        html.A('sélectionnez un fichier')
                    ]),
                    style={
                        'width': '100%',
                        'height': '60px',
                        'lineHeight': '60px',
                        'borderWidth': '1px',
                        'borderStyle': 'dashed',
                        'borderRadius': '5px',
                        'textAlign': 'center',
                        'margin': '10px 0'
                    },
                    multiple=False
                ),
                html.Div(id='output-data-upload'),
            ]),
            
            # Contrôles
            html.Div([
                html.Label("Sélectionnez la colonne à analyser:"),
                dcc.Dropdown(
                    id='column-selector',
                    options=[],
                    value=None
                ),
                
                html.Label("Valeur alpha pour la détection automatique:"),
                dcc.Input(
                    id='alpha-input',
                    type='number',
                    value=3,
                    min=1,
                    max=10,
                    step=0.1
                ),
                
                html.Button('Détecter les valeurs aberrantes', id='detect-button'),
                html.Button('Supprimer les valeurs aberrantes', id='remove-button'),
                html.Button('Télécharger les données nettoyées', id='download-button'),
                dcc.Download(id='download-data')
            ], style={'width': '30%', 'display': 'inline-block', 'vertical-align': 'top', 'padding': '20px'}),
            
            # Graphique
            html.Div([
                dcc.Graph(id='timeseries-plot')
            ], style={'width': '70%', 'display': 'inline-block'}),
        ]),
        
        html.Div(id='outlier-summary')
    ])
    
    def parse_contents(contents, filename):
        content_type, content_string = contents.split(',')
        decoded = base64.b64decode(content_string)
        
        try:
            if 'csv' in filename:
                df = pd.read_csv(io.StringIO(decoded.decode('utf-8')))
            elif 'xls' in filename:
                df = pd.read_excel(io.BytesIO(decoded))
            else:
                return None, f'Format de fichier non supporté: {filename}'
            
            # Conversion de la colonne TIMESTAMP
            if 'TIMESTAMP' in df.columns:
                df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
            
            return df, f'Fichier importé avec succès: {filename}'
        except Exception as e:
            return None, f'Erreur lors de l\'importation: {str(e)}'
    
    @app.callback(
        [Output('column-selector', 'options'),
         Output('column-selector', 'value'),
         Output('output-data-upload', 'children')],
        Input('upload-data', 'contents'),
        State('upload-data', 'filename')
    )
    def update_data(contents, filename):
        if contents is None:
            raise dash.exceptions.PreventUpdate
        
        df_new, message = parse_contents(contents, filename)
        if df_new is not None:
            # Mise à jour des données
            global df
            df = df_new
            
            # Sélection des colonnes numériques (sauf TIMESTAMP)
            numeric_cols = df.select_dtypes(include=np.number).columns
            numeric_cols = [col for col in numeric_cols if col != 'TIMESTAMP']
            
            options = [{'label': col, 'value': col} for col in numeric_cols]
            value = numeric_cols[0] if numeric_cols else None
            
            return options, value, html.Div(message)
        else:
            return [], None, html.Div(message)
    
    @app.callback(
        [Output('timeseries-plot', 'figure'),
         Output('outlier-summary', 'children')],
        [Input('detect-button', 'n_clicks'),
         Input('remove-button', 'n_clicks')],
        [State('column-selector', 'value'),
         State('alpha-input', 'value')],
        prevent_initial_call=True
    )
    def update_plot(detect_clicks, remove_clicks, column, alpha):
        if column is None:
            return {}, "Veuillez sélectionner une colonne à analyser"
        
        ctx = dash.callback_context
        if not ctx.triggered:
            return dash.no_update
        
        button_id = ctx.triggered[0]['prop_id'].split('.')[0]
        
        if button_id == 'detect-button':
            # Détection automatique des valeurs aberrantes
            q1 = df[column].quantile(0.25)
            q3 = df[column].quantile(0.75)
            iqr = q3 - q1
            lower_bound = q1 - alpha * iqr
            upper_bound = q3 + alpha * iqr
            
            outliers = df[column][(df[column] < lower_bound) | (df[column] > upper_bound)].index
            
            # Création du graphique
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=df['TIMESTAMP'], y=df[column],
                                   mode='lines', name='Données'))
            fig.add_trace(go.Scatter(x=df.loc[outliers, 'TIMESTAMP'],
                                   y=df.loc[outliers, column],
                                   mode='markers',
                                   marker=dict(color='red', size=8),
                                   name='Valeurs aberrantes'))
            
            summary = [
                html.P(f"Nombre de valeurs aberrantes détectées: {len(outliers)}"),
                html.P(f"Indices des valeurs aberrantes: {', '.join(map(str, outliers))}")
            ]
            
            return fig, summary
        
        elif button_id == 'remove-button':
            # Suppression des valeurs aberrantes
            q1 = df[column].quantile(0.25)
            q3 = df[column].quantile(0.75)
            iqr = q3 - q1
            lower_bound = q1 - alpha * iqr
            upper_bound = q3 + alpha * iqr
            
            df.loc[(df[column] < lower_bound) | (df[column] > upper_bound), column] = np.nan
            
            # Mise à jour du graphique
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=df['TIMESTAMP'], y=df[column],
                                   mode='lines', name='Données nettoyées'))
            
            summary = [html.P("Valeurs aberrantes supprimées. Les données ont été mises à jour.")]
            
            return fig, summary
    
    @app.callback(
        Output('download-data', 'data'),
        Input('download-button', 'n_clicks'),
        prevent_initial_call=True
    )
    def download_data(n_clicks):
        return dcc.send_data_frame(df.to_csv, 'cleaned_data.csv', index=False)
    
    return app


def plot_sap_flow_by_time_scale(df: pd.DataFrame,
                               time_scale: str = 'daily',
                               sap_flow_cols: Optional[List[str]] = None) -> go.Figure:
    """
    Crée un graphique du flux de sève selon différentes échelles temporelles.
    
    Args:
        df (pd.DataFrame): DataFrame contenant les données avec une colonne TIMESTAMP
        time_scale (str): Échelle temporelle ('daily', 'weekly', 'monthly')
        sap_flow_cols (Optional[List[str]]): Liste des colonnes de flux de sève à tracer
    
    Returns:
        go.Figure: Figure Plotly avec les graphiques de flux de sève
    """
    # Conversion du TIMESTAMP en datetime
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    
    # Identification des colonnes de flux de sève si non spécifiées
    if sap_flow_cols is None:
        sap_flow_cols = [col for col in df.columns if col.startswith('sap_flow_')]
    
    # Création des groupes temporels selon l'échelle choisie
    if time_scale == 'daily':
        grouped = df.groupby(df['TIMESTAMP'].dt.date)
    elif time_scale == 'weekly':
        grouped = df.groupby(df['TIMESTAMP'].dt.isocalendar().week)
    elif time_scale == 'monthly':
        grouped = df.groupby(df['TIMESTAMP'].dt.to_period('M'))
    else:
        raise ValueError("time_scale doit être 'daily', 'weekly' ou 'monthly'")
    
    # Calcul des moyennes pour chaque groupe
    means = grouped[sap_flow_cols].mean()
    
    # Création du graphique
    fig = go.Figure()
    
    for col in sap_flow_cols:
        fig.add_trace(go.Scatter(x=means.index.astype(str),
                               y=means[col],
                               mode='lines+markers',
                               name=col))
    
    # Mise en forme du graphique
    fig.update_layout(
        title=f'Flux de sève - Moyenne {time_scale}',
        xaxis_title='Temps',
        yaxis_title='Flux de sève',
        showlegend=True
    )
    
    return fig
